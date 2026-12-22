//! `generate_image`: makes a picture through the local model server's OpenAI-style images endpoint
//! (Strata's `POST /v1/images/generations`), saves the PNG next to the work and shows it in the chat.

use std::path::{Path, PathBuf};
use std::time::Duration;

use base64::Engine;
use rmcp::model::{Annotations, CallToolResult, ContentBlock, TextContent};
use schemars::JsonSchema;
use serde::Deserialize;
use serde_json::{json, Value};
use tokio_util::sync::CancellationToken;

use super::edit::resolve_path;

/// Config key (or environment variable) for the images endpoint.
pub const IMAGE_ENDPOINT_KEY: &str = "GOOSE_IMAGE_ENDPOINT";
/// Config key (secret, config value or environment variable) for the image server's API key, sent as a Bearer token.
pub const IMAGE_API_KEY_KEY: &str = "GOOSE_IMAGE_API_KEY";
const DEFAULT_IMAGE_ENDPOINT: &str = "http://127.0.0.1:8080/v1/images/generations";
/// Config key (or environment variable) for the image model switcher (StrataTray's control port).
/// Set it to "off" to never switch.
pub const IMAGE_SWITCH_URL_KEY: &str = "GOOSE_IMAGE_SWITCH_URL";
const DEFAULT_IMAGE_SWITCH_URL: &str = "http://127.0.0.1:8081/image";
/// StrataTray's control port. Reaching it is how goose infers the integration exists (see
/// `strata_mode_decision`) instead of waiting for an env var that only one launcher would set.
const STRATA_TRAY_PORT: u16 = 8081;
/// Config key (or environment variable) for the Strata integration: the tray's control port on 8081
/// for switching the image model, and Strata's own job reporting.
///
/// **Three-state, not a switch:** set it on (`1/true/yes/on`) to force the integration; set it off
/// (`0/false/no/off`) to forbid it even on a box that has the tray; leave it **unset** and goose uses
/// the tray if something is actually listening on 8081. Leaving it unset used to mean "off", which
/// meant starting Goose any way other than `cow/launcher/goose-launch.ps1` silently lost the image
/// model picker with "the image model switcher is off" - on the one machine that has StrataTray.
pub const STRATA_MODE_KEY: &str = "GOOSE_STRATA_MODE";
/// A switch restarts the server, which can take minutes.
const SWITCH_TIMEOUT: Duration = Duration::from_secs(10 * 60);
/// A full-precision model at many steps can take minutes; Strata's own job limit is an hour.
const GENERATE_TIMEOUT: Duration = Duration::from_secs(60 * 60);
const DEFAULT_DIR: &str = "generated-images";

fn visible_text(text: impl Into<String>) -> ContentBlock {
    ContentBlock::Text(
        TextContent::new(text).with_annotations(Annotations::default().with_priority(0.0)),
    )
}

#[derive(Debug, Deserialize, JsonSchema)]
pub struct ImageGenerateParams {
    /// What the image should show. Be specific: subject, setting, style, lighting, composition.
    pub prompt: String,
    /// "WIDTHxHEIGHT", each side a multiple of 32 from 256 to 2048. Default 1024x1024.
    #[serde(default)]
    pub size: Option<String>,
    /// Seed for a repeatable image. Default: random (the result says which was used).
    #[serde(default)]
    pub seed: Option<u64>,
    /// Denoising steps. Leave unset for the server's default.
    #[serde(default)]
    pub steps: Option<u32>,
    /// Where to save the PNG, relative to the working directory.
    /// Default: generated-images/<time>-<seed>.png
    #[serde(default)]
    pub save_as: Option<String>,
}

pub struct GenerateTool;

impl GenerateTool {
    pub fn new() -> Self {
        Self
    }

    pub async fn generate_with_cwd(
        &self,
        params: ImageGenerateParams,
        working_dir: Option<&Path>,
        cancel_token: CancellationToken,
    ) -> CallToolResult {
        let endpoint = crate::config::Config::global()
            .get_param::<String>(IMAGE_ENDPOINT_KEY)
            .ok()
            .filter(|value| !value.trim().is_empty())
            .unwrap_or_else(|| DEFAULT_IMAGE_ENDPOINT.to_string());
        let config = crate::config::Config::global();
        let api_key = config
            .get_secret::<String>(IMAGE_API_KEY_KEY)
            .or_else(|_| config.get_param::<String>(IMAGE_API_KEY_KEY))
            .ok()
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty());
        // Always the image model the user picked (chat bar picker / tray). The agent never picks one:
        // a switch restarts the model server and unloads the text model.
        let work = generate(&endpoint, api_key.as_deref(), &params, working_dir);
        tokio::select! {
            result = work => match result {
                Ok(done) => done.into_result(&params.prompt),
                Err(error) => CallToolResult::error(vec![visible_text(format!("Error: {error}"))]),
            },
            () = cancel_token.cancelled() => {
                CallToolResult::error(vec![visible_text("Error: image generation was cancelled")])
            }
        }
    }
}

impl Default for GenerateTool {
    fn default() -> Self {
        Self::new()
    }
}

struct Generated {
    png_base64: String,
    saved_to: PathBuf,
    seed: Option<u64>,
    seconds: Option<f64>,
    size: String,
}

impl Generated {
    fn into_result(self, prompt: &str) -> CallToolResult {
        let seed = self.seed.map(|s| format!(", seed {s}")).unwrap_or_default();
        let secs = self
            .seconds
            .map(|s| format!(" in {s:.0} s"))
            .unwrap_or_default();
        let mut result = CallToolResult::success(vec![
            visible_text(format!(
                "Generated a {} image{secs}{seed}. Saved to {}.",
                self.size,
                self.saved_to.display()
            )),
            ContentBlock::image(self.png_base64, "image/png".to_string()),
        ]);
        result.structured_content = Some(json!({
            "prompt": prompt,
            "path": self.saved_to.to_string_lossy(),
            "size": self.size,
            "seed": self.seed,
            "seconds": self.seconds,
        }));
        result
    }
}

/// Did the user say anything at all? `Some` means an explicit answer that must beat auto-detection,
/// including an explicit "off" - which is how a Strata box keeps goose from ever touching the tray.
fn strata_mode_explicit(raw: Option<&str>) -> Option<bool> {
    match raw.map(str::trim).map(str::to_ascii_lowercase).as_deref() {
        Some(v) if matches!(v, "1" | "true" | "yes" | "on") => Some(true),
        Some(v) if matches!(v, "0" | "false" | "no" | "off") => Some(false),
        _ => None,
    }
}

/// Three states, so the rule is testable without a socket: an explicit answer wins; otherwise use the
/// tray when there is one. This is the fix for "why can't goose turn it on" - a box with StrataTray
/// running should not need GOOSE_STRATA_MODE set by whichever launcher happened to start the app.
fn strata_mode_decision(explicit: Option<&str>, tray_reachable: bool) -> bool {
    match strata_mode_explicit(explicit) {
        Some(answer) => answer,
        None => tray_reachable,
    }
}

/// Is StrataTray's control port listening? A cheap TCP connect with a short timeout: the tray answers
/// GET /image there, so reachability is the honest signal that this machine has the integration. A
/// wrong-tenant listener on 8081 is harmless - the switcher request itself would fail and goose falls
/// back to drawing with the current model, which is what "off" means.
fn strata_tray_reachable() -> bool {
    let addr = std::net::SocketAddr::new(
        std::net::IpAddr::V4(std::net::Ipv4Addr::LOCALHOST),
        STRATA_TRAY_PORT,
    );
    std::net::TcpStream::connect_timeout(&addr, std::time::Duration::from_millis(250)).is_ok()
}

/// The reachability probe is cached so opening the picker does not pay 250 ms every time - but only for
/// a few seconds, because starting or quitting StrataTray should take effect without restarting goose.
fn tray_reachable_cached() -> bool {
    use std::sync::Mutex;
    use std::sync::OnceLock;
    use std::time::{Duration, Instant};
    static CACHE: OnceLock<Mutex<Option<(Instant, bool)>>> = OnceLock::new();
    let cell = CACHE.get_or_init(|| Mutex::new(None));
    if let Ok(guard) = cell.lock() {
        if let Some((at, value)) = *guard {
            if at.elapsed() < Duration::from_secs(5) {
                return value;
            }
        }
    }
    let value = strata_tray_reachable();
    if let Ok(mut guard) = cell.lock() {
        *guard = Some((Instant::now(), value));
    }
    value
}

pub fn strata_mode_on() -> bool {
    strata_mode_decision(
        crate::config::Config::global()
            .get_param::<String>(STRATA_MODE_KEY)
            .ok()
            .as_deref(),
        tray_reachable_cached(),
    )
}

/// The image model switcher's URL. An explicit `GOOSE_IMAGE_SWITCH_URL` always wins; otherwise the
/// tray's control port is used only in Strata mode, and off means "do not try to switch" - which is
/// what a machine without StrataTray wants (it used to fail with "is StrataTray running?").
pub fn image_switch_url() -> String {
    let configured = crate::config::Config::global()
        .get_param::<String>(IMAGE_SWITCH_URL_KEY)
        .ok()
        .map(|value| value.trim().to_string())
        .filter(|value| !value.is_empty());
    image_switch_url_value(configured.as_deref(), strata_mode_on())
}

fn image_switch_url_value(configured: Option<&str>, strata_on: bool) -> String {
    if let Some(value) = configured {
        return value.to_string();
    }
    if strata_on {
        DEFAULT_IMAGE_SWITCH_URL.to_string()
    } else {
        "off".to_string()
    }
}

fn switcher_off(url: &str) -> bool {
    url.eq_ignore_ascii_case("off")
}

#[derive(Debug, Default, Clone, PartialEq)]
pub struct ImageModelList {
    pub current: Option<String>,
    pub models: Vec<String>,
}

/// The image models the switcher offers and the one in use.
pub async fn list_image_models(url: &str) -> Result<ImageModelList, String> {
    if switcher_off(url) {
        return Err(format!(
            "the image model switcher is off ({IMAGE_SWITCH_URL_KEY}); to use StrataTray leave it \
             unset and keep the tray running, or set {STRATA_MODE_KEY}=1"
        ));
    }
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .build()
        .map_err(|error| format!("failed to create HTTP client: {error}"))?;
    let response = client.get(url).send().await.map_err(|error| {
        format!(
            "the image model switcher at {url} did not answer (is StrataTray running?): {error}"
        )
    })?;
    let status = response.status();
    let body: Value = response
        .json()
        .await
        .map_err(|error| format!("the image model switcher at {url} sent no JSON: {error}"))?;
    if !status.is_success() {
        let message = body["error"].as_str().unwrap_or("no reason given");
        return Err(format!(
            "the image model switcher at {url} answered {status}: {message}"
        ));
    }
    Ok(ImageModelList {
        current: body["model"].as_str().map(str::to_string),
        models: body["models"]
            .as_array()
            .map(|all| {
                all.iter()
                    .filter_map(|m| m.as_str().map(str::to_string))
                    .collect()
            })
            .unwrap_or_default(),
    })
}

/// Asks the switcher to put `model` on the image server. One that refuses is always an error, because
/// the picture would otherwise come from another model without saying so. One that does not answer is
/// an error only when `strict` (an explicit switch); before a drawing the server keeps what it has.
pub async fn switch_image_model(url: &str, model: &str, strict: bool) -> Result<(), String> {
    if model.is_empty() {
        return Err("no image model named".to_string());
    }
    if switcher_off(url) {
        return if strict {
            Err(format!(
                "the image model switcher is off ({IMAGE_SWITCH_URL_KEY}); to use StrataTray leave it \
                 unset and keep the tray running, or set {STRATA_MODE_KEY}=1"
            ))
        } else {
            Ok(())
        };
    }
    let client = reqwest::Client::builder()
        .timeout(SWITCH_TIMEOUT)
        .build()
        .map_err(|error| format!("failed to create HTTP client: {error}"))?;
    let response = match client
        .post(url)
        .json(&json!({ "model": model }))
        .send()
        .await
    {
        Ok(response) => response,
        Err(error) if strict => {
            return Err(format!(
                "the image model switcher at {url} did not answer (is StrataTray running?): {error}"
            ));
        }
        Err(error) => {
            tracing::debug!("image model switcher at {url} did not answer ({error}); drawing with the current model");
            return Ok(());
        }
    };
    if response.status().is_success() {
        return Ok(());
    }
    let status = response.status();
    let body = response.text().await.unwrap_or_default();
    let message = serde_json::from_str::<Value>(&body)
        .ok()
        .and_then(|v| v["error"].as_str().map(str::to_string))
        .unwrap_or(body);
    Err(format!(
        "could not switch the image model to '{model}': the switcher at {url} answered {status}: {message}"
    ))
}

async fn generate(
    endpoint: &str,
    api_key: Option<&str>,
    params: &ImageGenerateParams,
    working_dir: Option<&Path>,
) -> Result<Generated, String> {
    if params.prompt.trim().is_empty() {
        return Err("prompt cannot be empty".to_string());
    }
    let size = params
        .size
        .clone()
        .unwrap_or_else(|| "1024x1024".to_string());

    let mut body = json!({
        "prompt": params.prompt,
        "n": 1,
        "size": size,
        "response_format": "b64_json",
    });
    if let Some(seed) = params.seed {
        body["seed"] = json!(seed);
    }
    if let Some(steps) = params.steps {
        body["steps"] = json!(steps);
    }

    let client = reqwest::Client::builder()
        .timeout(GENERATE_TIMEOUT)
        .build()
        .map_err(|error| format!("failed to create HTTP client: {error}"))?;
    let mut request = client.post(endpoint).json(&body);
    if let Some(key) = api_key {
        request = request.bearer_auth(key);
    }
    let response = request
        .send()
        .await
        .map_err(|error| format!("could not reach the image server at {endpoint}: {error}"))?;
    let status = response.status();
    let text = response
        .text()
        .await
        .map_err(|error| format!("failed to read the image server's answer: {error}"))?;
    let answer: Value = serde_json::from_str(&text).unwrap_or(Value::Null);
    if !status.is_success() {
        let message = answer["error"]["message"]
            .as_str()
            .map(str::to_string)
            .unwrap_or_else(|| text.chars().take(500).collect());
        return Err(format!("the image server answered {status}: {message}"));
    }

    let first = &answer["data"][0];
    let png_base64 = first["b64_json"]
        .as_str()
        .ok_or_else(|| "the image server's answer has no data[0].b64_json".to_string())?
        .to_string();
    let png = base64::prelude::BASE64_STANDARD
        .decode(&png_base64)
        .map_err(|error| format!("the image server sent invalid base64: {error}"))?;
    let seed = first["seed"].as_u64().or(params.seed);
    let seconds = answer["strata"]["seconds"].as_f64();

    let saved_to = match &params.save_as {
        Some(path) if !path.trim().is_empty() => resolve_path(path, working_dir),
        _ => {
            let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S");
            let name = match seed {
                Some(seed) => format!("{stamp}-{seed}.png"),
                None => format!("{stamp}.png"),
            };
            resolve_path(&format!("{DEFAULT_DIR}/{name}"), working_dir)
        }
    };
    if let Some(parent) = saved_to.parent() {
        std::fs::create_dir_all(parent)
            .map_err(|error| format!("could not create {}: {error}", parent.display()))?;
    }
    std::fs::write(&saved_to, &png)
        .map_err(|error| format!("could not save {}: {error}", saved_to.display()))?;

    Ok(Generated {
        png_base64,
        saved_to,
        seed,
        seconds,
        size,
    })
}

#[cfg(test)]
mod tests {
    #[test]
    fn an_explicit_answer_beats_the_tray() {
        // On: stated, whatever the machine has.
        for on in ["1", "true", "TRUE", "yes", "on", " on "] {
            assert!(strata_mode_decision(Some(on), false), "{on} should mean on");
            assert!(strata_mode_decision(Some(on), true), "{on} should mean on");
        }
        // Off: stated, even with a tray listening - this is how a Strata box keeps goose away from it.
        for off in ["0", "false", "no", "off", " OFF "] {
            assert!(
                !strata_mode_decision(Some(off), true),
                "{off} should mean off"
            );
            assert!(
                !strata_mode_decision(Some(off), false),
                "{off} should mean off"
            );
        }
        // Junk is not an answer: it falls through to the tray, it does not force anything.
        assert!(strata_mode_decision(Some("maybe"), true));
        assert!(!strata_mode_decision(Some("maybe"), false));
        assert!(
            strata_mode_decision(Some(""), true),
            "empty is not an answer either"
        );
        assert!(!strata_mode_decision(Some(""), false));
    }

    #[test]
    fn unset_uses_the_tray_that_is_actually_there() {
        // The fix: leaving GOOSE_STRATA_MODE unset no longer means "off" on a box running StrataTray.
        assert!(strata_mode_decision(None, true));
        // And a machine without the integration still points at the plain provider.
        assert!(!strata_mode_decision(None, false));
    }

    #[test]
    fn without_strata_mode_the_image_switcher_is_not_consulted() {
        // The default: no tray on this machine, so do not go looking for one (that used to fail with
        // "the image model switcher at http://127.0.0.1:8081/image did not answer").
        assert_eq!(image_switch_url_value(None, false), "off");
        // Strata mode (our box): the tray's control port, exactly as before.
        assert_eq!(image_switch_url_value(None, true), DEFAULT_IMAGE_SWITCH_URL);
        // An explicit GOOSE_IMAGE_SWITCH_URL wins in both modes, "off" included.
        assert_eq!(image_switch_url_value(Some("off"), true), "off");
        assert_eq!(
            image_switch_url_value(Some("http://h:9/image"), false),
            "http://h:9/image"
        );
    }

    use super::*;
    use wiremock::matchers::{body_partial_json, header, method, path};
    use wiremock::{Mock, MockServer, ResponseTemplate};

    // A 1x1 PNG.
    const PNG_B64: &str = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

    fn params(save_as: Option<&str>) -> ImageGenerateParams {
        ImageGenerateParams {
            prompt: "a red fox in snow".to_string(),
            size: Some("512x512".to_string()),
            seed: Some(42),
            steps: Some(30),
            save_as: save_as.map(str::to_string),
        }
    }

    #[tokio::test]
    async fn saves_the_png_and_reports_seed_and_time() {
        let server = MockServer::start().await;
        Mock::given(method("POST"))
            .and(path("/v1/images/generations"))
            .and(header("authorization", "Bearer 345!2"))
            .and(body_partial_json(json!({
                "prompt": "a red fox in snow",
                "size": "512x512",
                "seed": 42,
                "steps": 30,
                "response_format": "b64_json",
            })))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({
                "created": 1,
                "data": [{"b64_json": PNG_B64, "seed": 42}],
                "strata": {"seconds": 41.6, "steps": 30},
            })))
            .expect(1)
            .mount(&server)
            .await;
        let dir = tempfile::tempdir().unwrap();

        let done = generate(
            &format!("{}/v1/images/generations", server.uri()),
            Some("345!2"),
            &params(Some("art/fox.png")),
            Some(dir.path()),
        )
        .await
        .unwrap();

        assert_eq!(done.saved_to, dir.path().join("art/fox.png"));
        assert_eq!(
            std::fs::read(&done.saved_to).unwrap(),
            base64::prelude::BASE64_STANDARD.decode(PNG_B64).unwrap()
        );
        let result = done.into_result("a red fox in snow");
        assert_eq!(result.is_error, Some(false));
        let text = result.content[0].as_text().unwrap().text.clone();
        assert!(text.contains("512x512 image in 42 s, seed 42"), "{text}");
        assert!(result.content[1].as_image().is_some());
    }

    #[tokio::test]
    async fn default_location_is_generated_images_with_the_seed_in_the_name() {
        let server = MockServer::start().await;
        Mock::given(method("POST"))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({
                "data": [{"b64_json": PNG_B64, "seed": 7}],
            })))
            .mount(&server)
            .await;
        let dir = tempfile::tempdir().unwrap();

        let done = generate(&server.uri(), None, &params(None), Some(dir.path()))
            .await
            .unwrap();

        assert_eq!(
            done.saved_to.parent().unwrap(),
            dir.path().join(DEFAULT_DIR)
        );
        let name = done.saved_to.file_name().unwrap().to_string_lossy();
        assert!(name.ends_with("-7.png"), "{name}");
    }

    #[tokio::test]
    async fn the_servers_own_error_message_comes_through() {
        let server = MockServer::start().await;
        Mock::given(method("POST"))
            .respond_with(ResponseTemplate::new(400).set_body_json(json!({
                "error": {"message": "size 500x500: each side a multiple of 32 from 256 to 2048"}
            })))
            .mount(&server)
            .await;

        let error = generate(&server.uri(), None, &params(None), None)
            .await
            .err()
            .unwrap();

        assert!(error.contains("400"), "{error}");
        assert!(error.contains("each side a multiple of 32"), "{error}");
    }

    #[tokio::test]
    async fn the_switcher_is_asked_for_the_model() {
        let server = MockServer::start().await;
        Mock::given(method("POST"))
            .and(path("/image"))
            .and(body_partial_json(
                json!({"model": "qwen-image-2.1-turbo-Q8_0"}),
            ))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({"switched": true})))
            .expect(1)
            .mount(&server)
            .await;
        switch_image_model(
            &format!("{}/image", server.uri()),
            "qwen-image-2.1-turbo-Q8_0",
            false,
        )
        .await
        .unwrap();
    }

    #[tokio::test]
    async fn a_refused_switch_is_an_error_with_the_switchers_reason() {
        let server = MockServer::start().await;
        Mock::given(method("POST"))
            .respond_with(ResponseTemplate::new(409).set_body_json(json!({
                "error": "no image model \"x\"; there are: qwen-image-2.1-turbo-F16, qwen-image-2.1-turbo-Q8_0"
            })))
            .mount(&server)
            .await;
        let error = switch_image_model(&format!("{}/image", server.uri()), "x", false)
            .await
            .err()
            .unwrap();
        assert!(error.contains("409"), "{error}");
        assert!(
            error.contains("there are: qwen-image-2.1-turbo-F16"),
            "{error}"
        );
    }

    #[tokio::test]
    async fn a_silent_switcher_is_not_an_error() {
        switch_image_model("http://127.0.0.1:9/image", "anything", false)
            .await
            .unwrap();
    }

    #[tokio::test]
    async fn an_explicit_switch_says_when_the_switcher_is_not_there() {
        let error = switch_image_model("http://127.0.0.1:9/image", "anything", true)
            .await
            .err()
            .unwrap();
        assert!(error.contains("did not answer"), "{error}");
    }

    #[tokio::test]
    async fn the_list_comes_from_the_switcher() {
        let server = MockServer::start().await;
        Mock::given(method("GET"))
            .and(path("/image"))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({
                "model": "qwen-image-2.1-turbo-F16",
                "models": ["qwen-image-2.1-turbo-F16", "qwen-image-2.1-turbo-Q8_0"],
            })))
            .mount(&server)
            .await;
        let list = list_image_models(&format!("{}/image", server.uri()))
            .await
            .unwrap();
        assert_eq!(list.current.as_deref(), Some("qwen-image-2.1-turbo-F16"));
        assert_eq!(list.models.len(), 2);
    }

    // The tray's contract, pinned. Shapes taken from StrataTray.cs ServeImage/SwitchImageTo and from
    // the payload this box's tray answered with.
    const TRAY_IMAGE_MODELS: [&str; 3] = [
        "qwen-image-2.1-turbo-F16",
        "qwen-image-2.1-turbo-Q8_0",
        "qwen-image-2.1-turbo-Q8_0 + abliterated-v2.0",
    ];

    #[tokio::test]
    async fn the_tray_reports_nothing_in_use_as_a_null_model() {
        // StrataTray.cs 1406: `current == null` becomes "model":null - image is off.
        let server = MockServer::start().await;
        Mock::given(method("GET"))
            .and(path("/image"))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({
                "model": Value::Null,
                "models": TRAY_IMAGE_MODELS,
            })))
            .mount(&server)
            .await;
        let list = list_image_models(&format!("{}/image", server.uri()))
            .await
            .unwrap();
        assert_eq!(
            list.current, None,
            "a null model is off, not a missing answer"
        );
        assert_eq!(list.models, TRAY_IMAGE_MODELS.to_vec());
        assert!(
            !list.models.iter().any(|m| m.eq_ignore_ascii_case("off")),
            "the tray keeps its Off entry to itself, which is why the picker renders one"
        );
    }

    #[tokio::test]
    async fn switching_image_off_posts_the_json_the_tray_demands() {
        // RefuseNonLocal (StrataTray.cs 1444) answers 403 unless a POST is application/json, and
        // SwitchImageTo reads the name from "model" (:1411) and treats "off" as its own case (:1509).
        // Matching all three here means a client change that drops the JSON body or the content type
        // fails this test instead of failing silently against the real tray.
        let server = MockServer::start().await;
        Mock::given(method("POST"))
            .and(path("/image"))
            .and(header("content-type", "application/json"))
            .and(body_partial_json(json!({ "model": "off" })))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({
                "model": "off", "switched": true
            })))
            .expect(1)
            .mount(&server)
            .await;
        switch_image_model(&format!("{}/image", server.uri()), "off", true)
            .await
            .unwrap();
    }

    #[tokio::test]
    async fn a_tray_that_refuses_the_request_is_not_a_silent_ok() {
        let server = MockServer::start().await;
        Mock::given(method("POST"))
            .and(path("/image"))
            .respond_with(ResponseTemplate::new(403).set_body_json(json!({
                "error": "web pages may not use the tray's control port"
            })))
            .mount(&server)
            .await;
        let error = switch_image_model(&format!("{}/image", server.uri()), "off", true)
            .await
            .err()
            .unwrap();
        assert!(error.contains("403"), "{error}");
        assert!(
            error.contains("control port"),
            "the tray's reason must reach the user: {error}"
        );
    }

    #[tokio::test]
    async fn an_empty_prompt_never_reaches_the_server() {
        let mut p = params(None);
        p.prompt = "  ".to_string();
        let error = generate("http://127.0.0.1:9/never", None, &p, None)
            .await
            .err()
            .unwrap();
        assert_eq!(error, "prompt cannot be empty");
    }
}
