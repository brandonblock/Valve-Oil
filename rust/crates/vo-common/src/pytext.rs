//! Text as Python's `str` methods read it, where an answer's bytes depend on it: what counts as whitespace, where lines
//! break, and what `int()` takes as a number.

/// Whether Python's `str.isspace()` is true for `character`, which `str.strip()` and the regular expression `\s`
/// follow. Unlike Rust's `char::is_whitespace`, it takes the separators U+001C to U+001F and not U+200B.
pub fn is_space(character: char) -> bool {
    matches!(
        character,
        '\t' | '\n' | '\u{0b}' | '\u{0c}' | '\r' | '\u{1c}'..='\u{1f}' | ' ' | '\u{85}' | '\u{a0}' | '\u{1680}'
            | '\u{2000}'..='\u{200a}' | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}'
    )
}

/// `text.strip()`.
pub fn strip(text: &str) -> &str {
    text.trim_matches(is_space)
}

/// `text.splitlines()`: lines without their ends, broken at `\n`, `\r`, `\r\n`, and Python's other line boundaries.
pub fn splitlines(text: &str) -> Vec<&str> {
    let mut lines = Vec::new();
    let mut start = 0;
    let mut characters = text.char_indices().peekable();
    while let Some((index, character)) = characters.next() {
        let boundary = matches!(
            character,
            '\n' | '\r' | '\u{0b}' | '\u{0c}' | '\u{1c}' | '\u{1d}' | '\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}'
        );
        if !boundary {
            continue;
        }
        lines.push(&text[start..index]);
        start = index + character.len_utf8();
        if character == '\r' && characters.peek().is_some_and(|(_, next)| *next == '\n') {
            characters.next();
            start += 1;
        }
    }
    if start < text.len() {
        lines.push(&text[start..]);
    }
    lines
}

/// A number as Python's `int()` reads text: surrounding whitespace, a sign, and single `_` between digits allowed.
pub fn parse_int(text: &str) -> Option<i128> {
    let text = strip(text);
    let (negative, digits) = match text.as_bytes().first()? {
        b'-' => (true, &text[1..]),
        b'+' => (false, &text[1..]),
        _ => (false, text),
    };
    if digits.is_empty() || digits.starts_with('_') || digits.ends_with('_') || digits.contains("__") {
        return None;
    }
    let cleaned: String = digits.chars().filter(|character| *character != '_').collect();
    if !cleaned.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    let value: i128 = cleaned.parse().ok()?;
    Some(if negative { -value } else { value })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strip_takes_pythons_whitespace() {
        assert_eq!(strip("\u{1c} a b \u{3000}\n"), "a b");
        assert_eq!(strip("\u{200b}a"), "\u{200b}a");
    }

    #[test]
    fn lines_break_where_python_breaks_them() {
        assert_eq!(splitlines("a\r\nb\rc\n\nd\u{2028}e\n"), ["a", "b", "c", "", "d", "e"]);
        assert_eq!(splitlines("a\r\r\n"), ["a", ""]);
        assert!(splitlines("").is_empty());
        assert_eq!(splitlines("no end"), ["no end"]);
    }

    #[test]
    fn numbers_read_as_int_reads_them() {
        assert_eq!(parse_int(" 300\n"), Some(300));
        assert_eq!(parse_int("+1_000"), Some(1000));
        assert_eq!(parse_int("-7"), Some(-7));
        for text in ["", "1__0", "_1", "1.5", "soon", "0x10"] {
            assert_eq!(parse_int(text), None, "{text}");
        }
    }
}
