//! Reading the files other parts of Valve Oil write, as the Python service read them: a field is used only when it has
//! the type it should, and text is cut to [`MAX_TEXT`] characters.

use std::fs;
use std::io::{self, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};

use serde_json::{Map, Value};
use vo_common::paths;

pub type Object = Map<String, Value>;

pub const MAX_TEXT: usize = 500;
pub const MAX_STATUS_BYTES: u64 = 262_144;
pub const MAX_BODY: u64 = 1024;

pub fn log(message: &str) {
    println!("{message}");
}

/// A printer path on this host.
pub fn host(path: &str) -> PathBuf {
    paths::host(path)
}

/// A JSON file of at most `limit` bytes at a printer path; None when it is missing, larger, or not JSON.
pub fn read_json(path: &str, limit: u64) -> Option<Value> {
    vo_common::jobs::read_json(&host(path), limit)
}

/// `value` when it is an object, else an empty one (`_record`).
pub fn record(value: Option<&Value>) -> Object {
    match value {
        Some(Value::Object(map)) => map.clone(),
        _ => Object::new(),
    }
}

/// The objects in `value` when it is a list (`_records`).
pub fn records(value: Option<&Value>) -> Vec<Object> {
    match value {
        Some(Value::Array(items)) => items.iter().filter_map(|item| item.as_object().cloned()).collect(),
        _ => Vec::new(),
    }
}

/// Text that isn't empty, cut to [`MAX_TEXT`] characters (`_text`).
pub fn text(value: Option<&Value>) -> Option<String> {
    match value {
        Some(Value::String(text)) if !text.is_empty() => Some(cut(text, MAX_TEXT)),
        _ => None,
    }
}

/// The first `count` characters of `text`.
pub fn cut(text: &str, count: usize) -> String {
    match text.char_indices().nth(count) {
        Some((end, _)) => text[..end].to_string(),
        None => text.to_string(),
    }
}

pub fn opt(value: Option<String>) -> Value {
    value.map_or(Value::Null, Value::String)
}

/// An integer as Python's `isinstance(value, int)` takes one, which counts `True` and `False`.
pub fn py_int(value: Option<&Value>) -> Option<i64> {
    match value {
        Some(Value::Number(number)) => number.as_i64(),
        Some(Value::Bool(flag)) => Some(i64::from(*flag)),
        _ => None,
    }
}

/// Whether `value == number` in Python, for a JSON value read from a file: an integer, a float, or a bool.
pub fn py_equals(value: Option<&Value>, number: i64) -> bool {
    match value {
        Some(Value::Number(found)) => found.as_i64() == Some(number) || found.as_f64() == Some(number as f64),
        Some(Value::Bool(flag)) => i64::from(*flag) == number,
        _ => false,
    }
}

/// Whether a JSON value read from a file equals an optional text in Python, where a missing key and null are None.
pub fn same_text(value: Option<&Value>, other: Option<&str>) -> bool {
    match (value, other) {
        (None | Some(Value::Null), None) => true,
        (Some(Value::String(found)), Some(other)) => found == other,
        _ => false,
    }
}

/// The time now in UTC, as `2026-12-06T10:00:00Z`.
pub fn now() -> String {
    vo_common::jobs::now_utc()
}

/// Seconds since 1970, as Python's `time.time()`.
pub fn unix_time() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|elapsed| elapsed.as_secs_f64())
        .unwrap_or(0.0)
}

pub fn is_file(path: &str) -> bool {
    host(path).is_file()
}

pub fn exists(path: &str) -> bool {
    host(path).exists()
}

/// Whether a file is there and not a link, as `path.is_file() and not path.is_symlink()`.
pub fn plain_file(path: &Path) -> bool {
    path.is_file() && !path.is_symlink()
}

/// Remove a file, which may be missing already.
pub fn remove(path: &Path) -> io::Result<()> {
    match fs::remove_file(path) {
        Err(error) if error.kind() != io::ErrorKind::NotFound => Err(error),
        _ => Ok(()),
    }
}

/// Write `text` to `path` whole through `.<name>.<pid>.tmp` beside it, made with `mode` and never one already there,
/// and a rename, as the Python service's `os.open(O_EXCL)` and `os.replace` did; synced first when `sync`.
pub fn replace_file(path: &Path, text: &str, mode: u32, sync: bool) -> io::Result<()> {
    let name = path
        .file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default();
    let temporary = path.with_file_name(format!(".{name}.{}.tmp", std::process::id()));
    let written = (|| {
        let mut file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(mode)
            .open(&temporary)?;
        file.write_all(text.as_bytes())?;
        if sync {
            file.sync_all()?;
        }
        drop(file);
        fs::rename(&temporary, path)
    })();
    let _ = remove(&temporary);
    written
}

/// An OS error as Python's `str(OSError)` gives one without a file name: `[Errno 2] No such file or directory`.
pub fn os_error_text(error: &io::Error) -> String {
    match error.raw_os_error() {
        Some(code) => format!("[Errno {code}] {}", vo_common::device::strerror(error)),
        None => error.to_string(),
    }
}

/// Python's `repr()` of a string, as the service's log lines quote network names.
pub fn py_repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(quote);
    for character in text.chars() {
        match character {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if !printable(c) => {
                let code = u32::from(c);
                if code < 0x100 {
                    out.push_str(&format!("\\x{code:02x}"));
                } else if code < 0x10000 {
                    out.push_str(&format!("\\u{code:04x}"));
                } else {
                    out.push_str(&format!("\\U{code:08x}"));
                }
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// Python's `str.isprintable()` for one character: not a control, format, private-use, or separator character other
/// than the space. (Unassigned code points, which Python also counts, aren't told apart.)
pub fn printable(character: char) -> bool {
    let code = u32::from(character);
    if character == ' ' {
        return true;
    }
    if character.is_control() || character.is_whitespace() {
        return false;
    }
    let format = matches!(code,
        0x00AD | 0x0600..=0x0605 | 0x061C | 0x06DD | 0x070F | 0x0890..=0x0891 | 0x08E2 | 0x180E | 0x200B..=0x200F
        | 0x202A..=0x202E | 0x2060..=0x2064 | 0x2066..=0x206F | 0xFEFF | 0xFFF9..=0xFFFB | 0x110BD | 0x110CD
        | 0x13430..=0x1343F | 0x1BCA0..=0x1BCA3 | 0x1D173..=0x1D17A | 0xE0001 | 0xE0020..=0xE007F);
    let private = matches!(code, 0xE000..=0xF8FF | 0xF0000..=0xFFFFD | 0x100000..=0x10FFFD);
    !(format || private)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn fields_are_read_as_python_read_them() {
        assert_eq!(text(Some(&json!("abc"))), Some("abc".into()));
        assert_eq!(text(Some(&json!(""))), None);
        assert_eq!(text(Some(&json!(5))), None);
        assert_eq!(text(Some(&json!("é".repeat(600)))).unwrap().chars().count(), 500);
        assert!(py_equals(Some(&json!(1)), 1));
        assert!(py_equals(Some(&json!(1.0)), 1));
        assert!(py_equals(Some(&json!(true)), 1));
        assert!(!py_equals(Some(&json!("1")), 1));
        assert!(same_text(None, None));
        assert!(same_text(Some(&Value::Null), None));
        assert!(!same_text(Some(&json!("a")), None));
        assert_eq!(py_int(Some(&json!(true))), Some(1));
        assert_eq!(py_int(Some(&json!(1.5))), None);
    }

    #[test]
    fn repr_quotes_as_python_does() {
        assert_eq!(py_repr("Shop"), "'Shop'");
        assert_eq!(py_repr("Nick's"), "\"Nick's\"");
        assert_eq!(py_repr("a'\"b"), "'a\\'\"b'");
        assert_eq!(py_repr("tab\there\u{1}"), "'tab\\there\\x01'");
        assert_eq!(py_repr("Café"), "'Café'");
    }

    #[test]
    fn printable_follows_python() {
        assert!(printable('a'));
        assert!(printable(' '));
        assert!(printable('é'));
        assert!(!printable('\n'));
        assert!(!printable('\u{a0}'));
        assert!(!printable('\u{200b}'));
        assert!(!printable('\u{e000}'));
    }
}
