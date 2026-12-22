//! JSON written as Python's `json.dumps` writes it, so answers and files keep the bytes the Python services wrote:
//! keys in insertion order, non-ASCII escaped, `", "` and `": "` between items unless compact, and floats as Python's
//! `repr` writes them.

use std::fmt::Write;

use serde_json::Value;

/// `json.dumps(value)`.
pub fn dumps(value: &Value) -> String {
    let mut out = String::new();
    write(&mut out, value, ", ", ": ");
    out
}

/// `json.dumps(value, separators=(",", ":"))`.
pub fn dumps_compact(value: &Value) -> String {
    let mut out = String::new();
    write(&mut out, value, ",", ":");
    out
}

/// `json.dumps(value, separators=(",", ":"), ensure_ascii=False, sort_keys=True)`: compact, with keys sorted and
/// text other than control characters written as it is.
pub fn dumps_compact_sorted_unicode(value: &Value) -> String {
    let mut out = String::new();
    write_sorted_unicode(&mut out, value);
    out
}

/// `json.dumps(value, indent=indent, sort_keys=sort_keys)`: each item on a line of its own, indented, with `","` and
/// `": "` between items and keys, and an empty list or object written `[]` or `{}`.
pub fn dumps_indented(value: &Value, indent: usize, sort_keys: bool) -> String {
    let mut out = String::new();
    write_indented(&mut out, value, indent, sort_keys, 0);
    out
}

fn write_indented(out: &mut String, value: &Value, indent: usize, sort_keys: bool, level: usize) {
    let newline = |out: &mut String, level: usize| {
        out.push('\n');
        out.extend(std::iter::repeat_n(' ', indent * level));
    };
    match value {
        Value::Array(items) if !items.is_empty() => {
            out.push('[');
            for (index, element) in items.iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                newline(out, level + 1);
                write_indented(out, element, indent, sort_keys, level + 1);
            }
            newline(out, level);
            out.push(']');
        }
        Value::Object(map) if !map.is_empty() => {
            let mut entries: Vec<(&String, &Value)> = map.iter().collect();
            if sort_keys {
                entries.sort_by(|left, right| left.0.cmp(right.0));
            }
            out.push('{');
            for (index, (name, element)) in entries.into_iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                newline(out, level + 1);
                string(out, name);
                out.push_str(": ");
                write_indented(out, element, indent, sort_keys, level + 1);
            }
            newline(out, level);
            out.push('}');
        }
        _ => write(out, value, ", ", ": "),
    }
}

fn write_sorted_unicode(out: &mut String, value: &Value) {
    match value {
        Value::String(text) => unicode_string(out, text),
        Value::Array(items) => {
            out.push('[');
            for (index, element) in items.iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                write_sorted_unicode(out, element);
            }
            out.push(']');
        }
        Value::Object(map) => {
            let mut entries: Vec<(&String, &Value)> = map.iter().collect();
            entries.sort_by(|left, right| left.0.cmp(right.0));
            out.push('{');
            for (index, (name, element)) in entries.into_iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                unicode_string(out, name);
                out.push(':');
                write_sorted_unicode(out, element);
            }
            out.push('}');
        }
        _ => write(out, value, ",", ":"),
    }
}

fn unicode_string(out: &mut String, text: &str) {
    quoted(out, text, false);
}

fn write(out: &mut String, value: &Value, item: &str, key: &str) {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(true) => out.push_str("true"),
        Value::Bool(false) => out.push_str("false"),
        Value::Number(number) => match (number.as_i64(), number.as_u64(), number.as_f64()) {
            (Some(int), _, _) => {
                let _ = write!(out, "{int}");
            }
            (_, Some(int), _) => {
                let _ = write!(out, "{int}");
            }
            (_, _, Some(float)) => out.push_str(&float_repr(float)),
            _ => out.push_str(&number.to_string()),
        },
        Value::String(text) => string(out, text),
        Value::Array(items) => {
            out.push('[');
            for (index, element) in items.iter().enumerate() {
                if index > 0 {
                    out.push_str(item);
                }
                write(out, element, item, key);
            }
            out.push(']');
        }
        Value::Object(map) => {
            out.push('{');
            for (index, (name, element)) in map.iter().enumerate() {
                if index > 0 {
                    out.push_str(item);
                }
                string(out, name);
                out.push_str(key);
                write(out, element, item, key);
            }
            out.push('}');
        }
    }
}

fn string(out: &mut String, text: &str) {
    quoted(out, text, true);
}

/// `text` in quotes and escaped, with all but printable ASCII escaped when `ascii`. Runs that need no escape, which most
/// text is whole, are copied at once.
fn quoted(out: &mut String, text: &str, ascii: bool) {
    out.push('"');
    let escaped = |byte: u8| matches!(byte, b'"' | b'\\' | 0..=0x1f) || (ascii && byte >= 0x7f);
    let mut rest = text;
    // The first byte to escape is always a character's first.
    while let Some(at) = rest.bytes().position(escaped) {
        out.push_str(&rest[..at]);
        let mut characters = rest[at..].chars();
        let character = characters.next().unwrap_or_default();
        rest = characters.as_str();
        match character {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            _ => {
                for unit in character.encode_utf16(&mut [0; 2]) {
                    let _ = write!(out, "\\u{unit:04x}");
                }
            }
        }
    }
    out.push_str(rest);
    out.push('"');
}

/// A float as Python's `repr` writes it, in the shortest digits that read back the same, with an exponent written
/// `e+16` or `e-05`.
pub fn float_repr(value: f64) -> String {
    if value.is_nan() {
        return "NaN".into();
    }
    if value.is_infinite() {
        return if value > 0.0 {
            "Infinity".into()
        } else {
            "-Infinity".into()
        };
    }
    // Rust's Debug form switches to an exponent at the same magnitudes as Python's repr.
    let text = format!("{value:?}");
    match text.split_once('e') {
        None => text,
        Some((mantissa, exponent)) => {
            let (sign, digits) = match exponent.strip_prefix('-') {
                Some(digits) => ('-', digits),
                None => ('+', exponent),
            };
            format!("{mantissa}e{sign}{digits:0>2}")
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn objects_read_as_pythons() {
        let value = json!({"error": "Missing X-Valve-Oil header.", "list": [1, 2.5, null, true], "z": {}, "a": "é"});
        assert_eq!(
            dumps(&value),
            r#"{"error": "Missing X-Valve-Oil header.", "list": [1, 2.5, null, true], "z": {}, "a": "\u00e9"}"#
        );
        assert_eq!(dumps_compact(&json!({"id": 1, "x": [1, 2]})), r#"{"id":1,"x":[1,2]}"#);
    }

    #[test]
    fn sorted_unicode_reads_as_pythons() {
        // json.dumps(value, separators=(",", ":"), ensure_ascii=False, sort_keys=True)
        let value = json!({"name": "é\u{7f}\u{1}", "center": [1.0, 2], "a": {"z": null, "b": -0.02}});
        assert_eq!(
            dumps_compact_sorted_unicode(&value),
            "{\"a\":{\"b\":-0.02,\"z\":null},\"center\":[1.0,2],\"name\":\"é\u{7f}\\u0001\"}"
        );
    }

    #[test]
    fn indented_reads_as_pythons() {
        // json.dumps(value, indent=2) and json.dumps(value, indent=2, sort_keys=True)
        let value = json!({"window": {"start": 2, "end": 5}, "list": [], "map": {}, "a": [1, "é"]});
        assert_eq!(
            dumps_indented(&value, 2, false),
            "{\n  \"window\": {\n    \"start\": 2,\n    \"end\": 5\n  },\n  \"list\": [],\n  \"map\": {},\n  \"a\": [\n    1,\n    \"\\u00e9\"\n  ]\n}"
        );
        assert_eq!(
            dumps_indented(&json!({"window": null, "timezone": "UTC"}), 2, true),
            "{\n  \"timezone\": \"UTC\",\n  \"window\": null\n}"
        );
    }

    #[test]
    fn strings_escape_as_pythons() {
        assert_eq!(
            dumps(&json!("a\"b\\c\n\u{1}\u{7f}😀")),
            r#""a\"b\\c\n\u0001\u007f\ud83d\ude00""#
        );
    }

    #[test]
    fn every_character_is_escaped_or_not_as_pythons() {
        // json.dumps(text), and with ensure_ascii=False, over each character alone and between others.
        for code in (0..0x3000).chain(0xfff0..0x10010).chain([0x10ffff]) {
            let Some(character) = char::from_u32(code) else {
                continue;
            };
            let short = match character {
                '"' => Some("\\\""),
                '\\' => Some("\\\\"),
                '\n' => Some("\\n"),
                '\r' => Some("\\r"),
                '\t' => Some("\\t"),
                '\u{8}' => Some("\\b"),
                '\u{c}' => Some("\\f"),
                _ => None,
            };
            let units = || {
                character
                    .encode_utf16(&mut [0; 2])
                    .iter()
                    .map(|unit| format!("\\u{unit:04x}"))
                    .collect::<String>()
            };
            let plain = character.to_string();
            let ascii = match short {
                Some(short) => short.to_string(),
                None if (' '..='~').contains(&character) => plain.clone(),
                None => units(),
            };
            let unicode = match short {
                Some(short) => short.to_string(),
                None if character < ' ' => units(),
                None => plain.clone(),
            };
            for (before, after) in [("", ""), ("a", "b"), ("\u{7f}", "\"")] {
                let text = format!("{before}{plain}{after}");
                let around = |before: &str, middle: &str, after: &str| format!("\"{before}{middle}{after}\"");
                let after = after.replace('"', "\\\"");
                assert_eq!(
                    dumps(&json!(text)),
                    around(&before.replace('\u{7f}', "\\u007f"), &ascii, &after)
                );
                assert_eq!(
                    dumps_compact_sorted_unicode(&json!(text)),
                    around(before, &unicode, &after)
                );
            }
        }
    }

    #[test]
    fn floats_read_as_pythons() {
        for (value, expected) in [
            (1.0, "1.0"),
            (0.1, "0.1"),
            (1e-5, "1e-05"),
            (0.0001, "0.0001"),
            (1e16, "1e+16"),
            (1e15, "1000000000000000.0"),
            (1.5e300, "1.5e+300"),
            (-2.5e-7, "-2.5e-07"),
            (1764000000.123, "1764000000.123"),
        ] {
            assert_eq!(float_repr(value), expected);
        }
    }
}
