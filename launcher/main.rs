#![windows_subsystem = "windows"]

use std::env;
use std::ffi::c_void;
use std::fs::{self, File};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Command, Stdio};

#[link(name = "user32")]
unsafe extern "system" {
    fn MessageBoxW(window: *mut c_void, text: *const u16, caption: *const u16, flags: u32) -> i32;
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn CreateMutexW(attributes: *mut c_void, owner: i32, name: *const u16) -> *mut c_void;
    fn GetLastError() -> u32;
}

fn wide(value: &str) -> Vec<u16> {
    value.encode_utf16().chain(Some(0)).collect()
}

fn run() -> Result<(), String> {
    let name = wide("Local\\StemDeck.Running");
    // Held until this launcher exits; Setup uses the same mutex before updating/uninstalling.
    let mutex = unsafe { CreateMutexW(std::ptr::null_mut(), 0, name.as_ptr()) };
    if mutex.is_null() {
        return Err(format!("起動ロックを作成できません: {}", std::io::Error::last_os_error()));
    }
    if unsafe { GetLastError() } == 183 {
        return Err("StemDeck はすでに起動しています。".into());
    }

    let exe = env::current_exe().map_err(|e| e.to_string())?;
    let root = exe.parent().ok_or("インストール先が見つかりません。")?;
    let local = PathBuf::from(env::var_os("LOCALAPPDATA").ok_or("LOCALAPPDATA が未設定です。")?)
        .join("StemDeck");
    let logs = local.join("logs");
    fs::create_dir_all(&logs).map_err(|e| format!("ログフォルダーを作成できません: {e}"))?;
    let log_path = logs.join("app.log");
    let log = File::create(&log_path).map_err(|e| format!("ログを作成できません: {e}"))?;
    let stderr = log.try_clone().map_err(|e| e.to_string())?;
    let python = root.join(".venv\\Scripts\\python.exe");
    if !python.is_file() {
        return Err("Python 環境が見つかりません。インストーラーを再実行してください。".into());
    }
    let data = env::var_os("STEMDECK_DATA_DIR").map(PathBuf::from)
        .unwrap_or_else(|| local.join("data"));
    let status = Command::new(python)
        .args(["-u", "-m", "backend.app"])
        .args(env::args_os().skip(1))
        .current_dir(root)
        .env("STEMDECK_DATA_DIR", data)
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(Stdio::null())
        .stdout(log)
        .stderr(stderr)
        .creation_flags(0x08000000) // CREATE_NO_WINDOW; retain stdout/stderr for diagnostics.
        .status()
        .map_err(|e| format!("StemDeck を起動できません: {e}"))?;
    if !status.success() {
        return Err(format!("StemDeck がエラーで終了しました ({status})。\nログ: {}", log_path.display()));
    }
    Ok(())
}

fn main() {
    if let Err(error) = run() {
        unsafe {
            MessageBoxW(std::ptr::null_mut(), wide(&error).as_ptr(), wide("StemDeck").as_ptr(), 0x10);
        }
        std::process::exit(1);
    }
}
