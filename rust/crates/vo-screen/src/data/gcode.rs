//! G-code text as VO UI writes it (`ui/src/components/control/gcode.ts`): numbers in plain decimals and parameter
//! values quoted when Klipper would split or misread them.

/// `gcodeNumber`: a number in plain decimals to six places, as JavaScript's `String(Number(v.toFixed(6)))` writes
/// it ("0.005", "-0.02", "250").
pub fn number(value: f64) -> String {
    if !value.is_finite() {
        return format!("{value}");
    }
    // toFixed(6) rounds the decimal it prints, so a value just under a half rounds down as it does in JavaScript.
    let rounded: f64 = format!("{value:.6}").parse().unwrap_or(value);
    if rounded == 0.0 {
        return "0".into();
    }
    format!("{rounded}")
}

/// `encodeGcodeParamValue`: quoted when it holds a space, quote, `#`, `;`, `=`, or backslash.
pub fn param(value: &str) -> String {
    if value.chars().any(|c| matches!(c, ' ' | '\'' | '"' | '#' | ';' | '=' | '\\')) {
        format!("\"{}\"", value.replace('\\', "\\\\").replace('"', "\\\""))
    } else {
        value.to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_as_vo_ui_writes_them() {
        assert_eq!(number(250.0), "250");
        assert_eq!(number(0.005), "0.005");
        assert_eq!(number(-0.02), "-0.02");
        assert_eq!(number(0.1 + 0.2), "0.3");
        assert_eq!(number(1e-7), "0");
        assert_eq!(number(-0.0000001), "0");
    }

    #[test]
    fn params_quoted_when_needed() {
        assert_eq!(param("chamber"), "chamber");
        assert_eq!(param("PART;M112"), "\"PART;M112\"");
        assert_eq!(param("A\"B"), "\"A\\\"B\"");
        assert_eq!(param("my heater"), "\"my heater\"");
    }
}
