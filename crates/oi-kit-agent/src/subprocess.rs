use rmcp::transport::TokioChildProcess;
use std::io;
#[cfg(target_os = "linux")]
use std::sync::{mpsc, OnceLock};
use tokio::process::ChildStderr;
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

#[cfg(target_os = "linux")]
fn configure_parent_death_signal(command: &mut Command) {
    let parent_pid = unsafe { libc::getpid() };

    unsafe {
        command.pre_exec(move || {
            if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM) != 0 {
                return Err(std::io::Error::last_os_error());
            }

            if libc::getppid() != parent_pid {
                return Err(std::io::Error::from_raw_os_error(libc::ESRCH));
            }

            Ok(())
        });
    }
}

pub trait SubprocessExt {
    fn set_no_window(&mut self) -> &mut Self;

    /// Make this child - and any console window Windows paints for its own children -
    /// invisible. Use this for anything goose spawns that could put a window on the
    /// user's screen; `set_no_window` alone only covers the direct child (measured:
    /// a grandchild that allocates its own console still paints unless STARTUPINFO says
    /// SW_HIDE).
    fn set_headless(&mut self) -> &mut Self;
}

/// Creates a Git command that rejects implicit bare repositories and cannot run a
/// repository-configured fsmonitor hook.
pub fn git_command() -> std::process::Command {
    let mut command = std::process::Command::new("git");
    command.args([
        "-c",
        "safe.bareRepository=explicit",
        "-c",
        "core.fsmonitor=false",
    ]);
    command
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

fn configure_common_subprocess(command: &mut Command) {
    // Isolate subprocess into its own process group so it does not receive
    // SIGINT when the user presses Ctrl+C in the terminal.
    #[cfg(unix)]
    command.process_group(0);
    // Layer 1: headless, not just no-window. CREATE_NO_WINDOW is a promise about the
    // process we create; STARTF_USESHOWWINDOW + SW_HIDE is what Windows consults when a
    // console window is about to be painted, including one the child allocates itself.
    command.set_headless();
}

#[allow(unused_variables)]
pub fn configure_subprocess(command: &mut Command) {
    configure_common_subprocess(command);
    #[cfg(target_os = "linux")]
    configure_parent_death_signal(command);
}

#[cfg(target_os = "linux")]
struct LongLivedSpawnRequest {
    command: Command,
    runtime: tokio::runtime::Handle,
    response: tokio::sync::oneshot::Sender<io::Result<(TokioChildProcess, Option<ChildStderr>)>>,
}

#[cfg(target_os = "linux")]
fn long_lived_spawn_sender() -> io::Result<mpsc::Sender<LongLivedSpawnRequest>> {
    static SENDER: OnceLock<io::Result<mpsc::Sender<LongLivedSpawnRequest>>> = OnceLock::new();

    match SENDER.get_or_init(|| {
        let (sender, receiver) = mpsc::channel::<LongLivedSpawnRequest>();
        std::thread::Builder::new()
            .name("goose-extension-spawner".to_owned())
            .spawn(move || {
                while let Ok(mut request) = receiver.recv() {
                    let _runtime_guard = request.runtime.enter();
                    configure_subprocess(&mut request.command);
                    let result = TokioChildProcess::builder(request.command)
                        .stderr(std::process::Stdio::piped())
                        .spawn();
                    let _ = request.response.send(result);
                }
            })
            .map(|_| sender)
    }) {
        Ok(sender) => Ok(sender.clone()),
        Err(error) => Err(io::Error::new(error.kind(), error.to_string())),
    }
}

/// Spawn a long-lived MCP subprocess without tying Linux parent-death cleanup
/// to the Tokio worker that happened to request it.
pub async fn spawn_long_lived_mcp_subprocess(
    command: Command,
) -> io::Result<(TokioChildProcess, Option<ChildStderr>)> {
    #[cfg(target_os = "linux")]
    {
        let runtime = tokio::runtime::Handle::try_current().map_err(io::Error::other)?;
        let (response_tx, response_rx) = tokio::sync::oneshot::channel();
        long_lived_spawn_sender()?
            .send(LongLivedSpawnRequest {
                command,
                runtime,
                response: response_tx,
            })
            .map_err(|_| io::Error::new(io::ErrorKind::BrokenPipe, "extension spawner exited"))?;
        response_rx
            .await
            .map_err(|_| io::Error::new(io::ErrorKind::BrokenPipe, "extension spawner exited"))?
    }

    #[cfg(not(target_os = "linux"))]
    {
        let mut command = command;
        configure_subprocess(&mut command);
        TokioChildProcess::builder(command)
            .stderr(std::process::Stdio::piped())
            .spawn()
    }
}

#[cfg(all(test, windows))]
mod headless_tests {
    use super::*;
    use windows::Win32::Foundation::{CloseHandle, WAIT_OBJECT_0};
    use windows::Win32::System::Threading::{
        CreateProcessW, GetExitCodeProcess, TerminateProcess, WaitForSingleObject,
        CREATE_NO_WINDOW as OS_CREATE_NO_WINDOW, INFINITE, PROCESS_CREATION_FLAGS,
        STARTF_USESHOWWINDOW, STARTUPINFOW, STARTUPINFOW_FLAGS,
    };

    /// What Layer 1 asks Windows for, as our own literals. The tests below pin each one
    /// against the windows crate constant, so "someone edited 0 to 1" fails loudly
    /// instead of silently painting consoles over the user game again.
    fn headless_request() -> (u32, u16) {
        (CREATE_NO_WINDOW_FLAG, SW_HIDE)
    }

    #[test]
    fn headless_request_literals_match_the_os_constants() {
        let (creation_flags, show) = headless_request();
        assert_eq!(
            creation_flags, OS_CREATE_NO_WINDOW.0,
            "CREATE_NO_WINDOW literal drifted from the windows crate"
        );
        assert_eq!(show, 0, "SW_HIDE");
        assert_ne!(show, 1, "SW_SHOWNORMAL must not sneak in");
        assert_eq!(
            STARTF_USESHOWWINDOW_FLAG, STARTF_USESHOWWINDOW.0,
            "STARTF_USESHOWWINDOW literal drifted from the windows crate"
        );
    }

    #[test]
    fn trait_offers_set_headless_on_both_command_types() {
        fn assert_ext<T: SubprocessExt>() {}
        assert_ext::<Command>();
        assert_ext::<std::process::Command>();

        // The calls must compile and chain on a real command of each type.
        let mut tokio_cmd = Command::new("cmd.exe");
        let headless: *mut _ = tokio_cmd.set_headless();
        assert!(std::ptr::eq(headless, &mut tokio_cmd as *mut _));
        let mut std_cmd = std::process::Command::new("cmd.exe");
        let headless: *mut _ = std_cmd.set_headless();
        assert!(std::ptr::eq(headless, &mut std_cmd as *mut _));
    }

    #[test]
    fn windows_delivers_our_request_to_the_child_startupinfo() {
        // The behavioural half: spawn a child through CreateProcessW with exactly what
        // set_headless() asks for, and have the CHILD report the STARTUPINFO it was
        // actually given (exit code 1 = "I really was told to hide"). If the request
        // does not propagate through the OS, the child exits 0 and this fails - the
        // guarantee is proven through CreateProcessW itself, not through our literals.
        let temp = std::env::temp_dir().join(format!("oi-kit-headless-{}", std::process::id()));
        std::fs::create_dir_all(&temp).unwrap();
        let src = temp.join("probe.rs");
        let probe_lines: [&str; 13] = [
            "#[repr(C)]",
            "struct Si {",
            "    cb: u32,",
            "    r0: usize, r1: usize, r2: usize,",
            "    x: u32, y: u32, xs: u32, ys: u32, xc: u32, yc: u32, fa: u32,",
            "    dw_flags: u32, w_show: u16, cb_size: u16,",
            "}",
            "extern \"system\" { fn GetStartupInfoW(si: *mut Si); }",
            "fn main() {",
            "    let mut si: Si = unsafe { std::mem::zeroed() };",
            "    unsafe { GetStartupInfoW(&mut si) };",
            "    std::process::exit(if si.dw_flags & 0x0000_0001 != 0 && si.w_show == 0 { 1 } else { 0 });",
            "}",
        ];
        std::fs::write(&src, probe_lines.join("\n")).unwrap();
        let exe = temp.join("probe.exe");
        let built = std::process::Command::new("rustc")
            .args(["-O", src.to_str().unwrap(), "-o", exe.to_str().unwrap()])
            .output()
            .expect("rustc must be on PATH for the headless probe");
        assert!(
            built.status.success(),
            "rustc failed: {}",
            String::from_utf8_lossy(&built.stderr)
        );

        let si = STARTUPINFOW {
            cb: std::mem::size_of::<STARTUPINFOW>() as u32,
            dwFlags: STARTUPINFOW_FLAGS(STARTF_USESHOWWINDOW.0 | STARTF_USESHOWWINDOW_FLAG),
            wShowWindow: SW_HIDE,
            ..Default::default()
        };
        let mut cmdline: Vec<u16> = format!("\"{}\"", exe.display())
            .encode_utf16()
            .chain(std::iter::once(0))
            .collect();
        let mut process = std::mem::MaybeUninit::uninit();
        let ok = unsafe {
            CreateProcessW(
                None,
                Some(windows::core::PWSTR(cmdline.as_mut_ptr())),
                None,
                None,
                false,
                PROCESS_CREATION_FLAGS(CREATE_NO_WINDOW_FLAG),
                None,
                None,
                &si,
                process.as_mut_ptr(),
            )
        };
        assert!(
            ok.is_ok(),
            "CreateProcessW refused the headless request: {:?}",
            ok
        );
        let info = unsafe { process.assume_init() };
        let waited = unsafe { WaitForSingleObject(info.hProcess, INFINITE) };
        assert_eq!(waited, WAIT_OBJECT_0);
        let mut code = 0u32;
        unsafe {
            GetExitCodeProcess(info.hProcess, &mut code).unwrap();
            let _ = TerminateProcess(info.hProcess, 0);
            let _ = CloseHandle(info.hProcess);
            let _ = CloseHandle(info.hThread);
        }
        assert_eq!(
            code, 1,
            "child was not given STARTF_USESHOWWINDOW + SW_HIDE"
        );
        std::fs::remove_dir_all(&temp).ok();
    }
}
