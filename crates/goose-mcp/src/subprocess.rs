#[cfg(not(windows))]
use std::sync::OnceLock;
use tokio::process::Command;

#[cfg(windows)]
const CREATE_NO_WINDOW_FLAG: u32 = 0x08000000;
/// `STARTUPINFO.wShowWindow` value meaning "paint nothing", from WinUser.h.
/// Kept as a literal (not the windows crate constant) so the tests can pin it:
/// if someone "fixes" this to 1 (SW_SHOWNORMAL) the assert fires.
#[cfg(all(windows, any(has_show_window, test)))]
const SW_HIDE: u16 = 0;

/// STARTUPINFO `dwFlags` bit that makes Windows honour `wShowWindow`.
#[cfg(all(windows, test))]
const STARTF_USESHOWWINDOW_FLAG: u32 = 0x0000_0001;

pub trait SubprocessExt {
    fn set_no_window(&mut self) -> &mut Self;

    /// Make this child - and any console window Windows paints for its own children -
    /// invisible. Use this for anything goose spawns that could put a window on the
    /// user's screen; `set_no_window` alone only covers the direct child (measured:
    /// a grandchild that allocates its own console still paints unless STARTUPINFO says
    /// SW_HIDE).
    fn set_headless(&mut self) -> &mut Self;
}

impl SubprocessExt for Command {
    fn set_no_window(&mut self) -> &mut Self {
        #[cfg(windows)]
        {
            self.creation_flags(CREATE_NO_WINDOW_FLAG);
        }
        self
    }

    fn set_headless(&mut self) -> &mut Self {
        self.set_no_window();
        #[cfg(all(windows, has_show_window))]
        {
            use std::os::windows::process::CommandExt;
            // STARTF_USESHOWWINDOW + wShowWindow, written by std show_window(): the value
            // Windows consults before painting a console, including one this child
            // allocates for its own grandchild. show_window is stable only from rustc
            // 1.100; build.rs probes the compiler and advertises cfg(has_show_window),
            // so on the pinned 1.99.0 (and the MSRV/WSL toolchains) this degrades to
            // CREATE_NO_WINDOW alone - never a build failure. Round-tripping through
            // std Command is how tokio exposes std-only CommandExt knobs.
            let mut std_cmd = std::mem::replace(self, Self::new("")).into_std();
            std_cmd.show_window(SW_HIDE);
            *self = Self::from(std_cmd);
        }
        self
    }
}

impl SubprocessExt for std::process::Command {
    fn set_no_window(&mut self) -> &mut Self {
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            self.creation_flags(CREATE_NO_WINDOW_FLAG);
        }
        self
    }

    fn set_headless(&mut self) -> &mut Self {
        self.set_no_window();
        #[cfg(all(windows, has_show_window))]
        {
            use std::os::windows::process::CommandExt;
            self.show_window(SW_HIDE);
        }
        self
    }
}

/// Resolve the user's full PATH by running a login shell.
///
/// When goosed is launched from a desktop app (e.g. Electron), it may inherit
/// a minimal PATH like `/usr/bin:/bin`. This function spawns a login shell to
/// source the user's profile and recover the full PATH.
///
/// Ported from `crates/goose/src/agents/platform_extensions/developer/shell.rs`
/// where it was introduced in #5774 for the developer extension. This makes the
/// same fix available to all MCP extensions in goose-mcp.
#[cfg(not(windows))]
fn resolve_login_shell_path() -> Option<String> {
    use process_wrap::std::{CommandWrap, ProcessSession};
    use std::path::PathBuf;
    use std::process::Stdio;

    // Prefer the user's configured shell so we source the right profile files.
    // Fall back to /bin/bash (common default) then sh as last resort.
    let shell = std::env::var("SHELL")
        .ok()
        .filter(|s| PathBuf::from(s).is_file())
        .unwrap_or_else(|| {
            if PathBuf::from("/bin/bash").is_file() {
                "/bin/bash".to_string()
            } else {
                "sh".to_string()
            }
        });

    let mut cmd = CommandWrap::from(std::process::Command::new(&shell));
    cmd.command_mut()
        .args(["-l", "-i", "-c", "echo $PATH"])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());

    // Spawn in a new session so that interactive shell job-control setup
    // cannot steal the terminal foreground from the parent goose process.
    cmd.wrap(ProcessSession);

    let child = cmd.spawn().ok()?;
    let output = child.wait_with_output().ok()?;
    if !output.status.success() {
        return None;
    }

    // Take the last non-empty line — interactive shells may emit
    // extra output from profile scripts before our echo.
    String::from_utf8_lossy(&output.stdout)
        .lines()
        .rev()
        .find(|line| !line.trim().is_empty())
        .map(|line| line.trim().to_string())
        .filter(|path| !path.is_empty())
}

/// Returns the user's full login shell PATH, resolved once and cached.
///
/// Call this before spawning subprocesses to ensure they inherit the user's
/// full PATH rather than the restricted one from the desktop app launcher.
#[cfg(not(windows))]
pub fn user_login_path() -> Option<&'static str> {
    static CACHED: OnceLock<Option<String>> = OnceLock::new();
    CACHED.get_or_init(resolve_login_shell_path).as_deref()
}

/// Merge the login shell PATH with the current process PATH.
///
/// Prepends login shell entries so user tools are found first, while
/// preserving any runtime PATH additions (e.g. from direnv, nix, or
/// auto-install helpers like ensure_peekaboo).
#[cfg(not(windows))]
pub fn merged_path() -> Option<String> {
    let login = user_login_path()?;
    let current = std::env::var("PATH").unwrap_or_default();
    if current.is_empty() {
        return Some(login.to_string());
    }
    // Deduplicate: login shell entries first, then any current entries not already present.
    let login_entries: Vec<&str> = login.split(':').collect();
    let mut seen: std::collections::HashSet<&str> = login_entries.iter().copied().collect();
    let mut merged = login_entries;
    for entry in current.split(':') {
        if seen.insert(entry) {
            merged.push(entry);
        }
    }
    Some(merged.join(":"))
}

#[cfg(all(test, windows))]
mod headless_tests {
    use super::*;
    use windows::Win32::System::Threading::{
        CREATE_NO_WINDOW as OS_CREATE_NO_WINDOW, STARTF_USESHOWWINDOW,
    };

    fn headless_request() -> (u32, u16) {
        (CREATE_NO_WINDOW_FLAG, SW_HIDE)
    }

    #[test]
    fn headless_request_literals_match_the_os_constants() {
        let (creation_flags, show) = headless_request();
        assert_eq!(creation_flags, OS_CREATE_NO_WINDOW.0);
        assert_eq!(show, 0, "SW_HIDE");
        assert_ne!(show, 1, "SW_SHOWNORMAL must not sneak in");
        assert_eq!(STARTF_USESHOWWINDOW_FLAG, STARTF_USESHOWWINDOW.0);
    }

    #[test]
    fn trait_offers_set_headless_on_both_command_types() {
        fn assert_ext<T: SubprocessExt>() {}
        assert_ext::<Command>();
        assert_ext::<std::process::Command>();

        let mut tokio_cmd = Command::new("cmd.exe");
        let headless: *mut _ = tokio_cmd.set_headless();
        assert!(std::ptr::eq(headless, &mut tokio_cmd as *mut _));
        let mut std_cmd = std::process::Command::new("cmd.exe");
        let headless: *mut _ = std_cmd.set_headless();
        assert!(std::ptr::eq(headless, &mut std_cmd as *mut _));
    }
}
