// Layer 1 (invisible spawns) needs std's `CommandExt::show_window`, which writes
// STARTF_USESHOWWINDOW + wShowWindow into the STARTUPINFO passed to CreateProcess. That method
// was stabilised in Rust 1.100; this workspace pins 1.99.0 in rust-toolchain.toml and CI keeps
// an MSRV job at rust-version = 1.95, so an unconditional call would break both. Ask the
// compiler we are actually being built with whether it has the method, and let subprocess.rs
// gate the call on the answer.
//
// Only Windows cares: off-Windows there is no console to paint.
fn main() {
    println!("cargo::rustc-check-cfg=cfg(has_show_window)");
    if std::env::var_os("CARGO_CFG_WINDOWS").is_none() {
        return;
    }
    println!("cargo::rerun-if-env-changed=RUSTC");

    let rustc = std::env::var("RUSTC").unwrap_or_else(|_| "rustc".to_string());
    let output = match std::process::Command::new(&rustc).arg("-vV").output() {
        Ok(output) => output,
        // If we cannot ask, assume the pinned toolchain (no show_window) - the same behaviour
        // every goose spawn had before Layer 1. A silent fallback to the weaker path beats a
        // build failure on an exotic toolchain.
        Err(_) => return,
    };
    let text = String::from_utf8_lossy(&output.stdout);
    let Some(release) = text.lines().find_map(|line| line.strip_prefix("release: ")) else {
        return;
    };
    // "1.100.0", "1.100.0-beta.1", "1.99.0 (abc 2026-01-01)" - read major.minor, ignore the rest.
    let mut parts = release.trim().split(['.', '-']);
    let Ok(major) = parts.next().unwrap_or("0").parse::<u32>() else {
        return;
    };
    let Ok(minor) = parts.next().unwrap_or("0").parse::<u32>() else {
        return;
    };
    if (major, minor) >= (1, 100) {
        println!("cargo::rustc-cfg=has_show_window");
    }
}
