//! Obico's state from its files: the server and link in `moonraker-obico.cfg`, read as Python's `configparser` reads
//! it, and the link code Valve Oil's Obico launcher writes to `vo-status.json` while the plugin waits to be linked.

use std::collections::HashMap;

use serde_json::{json, Map, Value};
use vo_common::{paths, pytext};

const CONFIG: &str = "/home/qidi/vo-addons/obico-data/moonraker-obico.cfg";
const STATUS: &str = "/home/qidi/vo-addons/obico-data/vo-status.json";
const CLOUD: &str = "https://app.obico.io";

type Section = HashMap<String, Vec<String>>;

/// An INI file as `configparser.ConfigParser(interpolation=None)` reads it: `[section]` headers, `name = value` or
/// `name: value` options with lower-case names, whole-line `#` and `;` comments, and indented continuation lines. A file
/// that isn't one gives what was read before the line that made it fail.
#[derive(Default)]
struct Ini {
    defaults: Section,
    sections: HashMap<String, Section>,
}

impl Ini {
    fn parse(text: &str) -> Ini {
        let mut ini = Ini::default();
        // None for DEFAULT, then the section's name.
        let mut current: Option<Option<String>> = None;
        let mut option: Option<String> = None;
        let mut indent_level = 0usize;
        for line in text.split_inclusive('\n') {
            let comment = matches!(pytext::strip(line).chars().next(), Some('#' | ';'));
            let value = if comment { "" } else { pytext::strip(line) };
            if value.is_empty() {
                if !comment {
                    if let (Some(section), Some(name)) = (&current, option.as_ref().filter(|name| !name.is_empty())) {
                        if let Some(values) = ini.section(section).get_mut(name) {
                            values.push(String::new());
                        }
                    }
                }
                continue;
            }
            let indent = line
                .chars()
                .take_while(|character| pytext::is_space(*character))
                .count();
            if let (Some(section), Some(name)) = (&current, option.as_ref().filter(|name| !name.is_empty())) {
                if indent > indent_level {
                    if let Some(values) = ini.section(section).get_mut(name) {
                        values.push(value.to_string());
                    }
                    continue;
                }
            }
            indent_level = indent;
            if let Some(header) = value
                .strip_prefix('[')
                .and_then(|rest| rest.rfind(']').map(|end| &rest[..end]))
            {
                if !header.is_empty() {
                    current = Some((header != "DEFAULT").then(|| header.to_string()));
                    if let Some(Some(name)) = &current {
                        ini.sections.entry(name.clone()).or_default();
                    }
                    option = None;
                    continue;
                }
            }
            let Some(section) = current.clone() else {
                break; // MissingSectionHeaderError
            };
            let Some(at) = value.find(['=', ':']) else {
                continue; // A ParsingError, raised once the file is read.
            };
            let name = value[..at].trim_end_matches(pytext::is_space).to_lowercase();
            let text = pytext::strip(&value[at + 1..]).to_string();
            ini.section(&section).insert(name.clone(), vec![text]);
            option = Some(name);
        }
        ini
    }

    fn section(&mut self, section: &Option<String>) -> &mut Section {
        match section {
            None => &mut self.defaults,
            Some(name) => self.sections.entry(name.clone()).or_default(),
        }
    }

    /// `parser.get(section, name, fallback="")`: the section's value, or DEFAULT's when the section exists.
    fn get(&self, section: &str, name: &str) -> String {
        let Some(values) = self.sections.get(section) else {
            return String::new();
        };
        let lines = values.get(name).or_else(|| self.defaults.get(name));
        lines
            .map(|lines| lines.join("\n").trim_end_matches(pytext::is_space).to_string())
            .unwrap_or_default()
    }
}

pub fn status() -> Value {
    let ini = std::fs::read(paths::host(CONFIG))
        .ok()
        .and_then(|bytes| String::from_utf8(bytes).ok())
        .map(|text| Ini::parse(&text))
        .unwrap_or_default();
    let url = ini.get("server", "url");
    let url = pytext::strip(&url);
    let server = pytext::strip(if url.is_empty() { CLOUD } else { url })
        .trim_end_matches('/')
        .to_string();
    let linked = !pytext::strip(&ini.get("server", "auth_token")).is_empty();
    let mut result = Map::new();
    result.insert("server".into(), json!(server));
    result.insert("cloud".into(), json!(server == CLOUD));
    result.insert("linked".into(), json!(linked));
    result.insert("discovering".into(), json!(false));
    if !linked {
        // The code Obico's server gave the plugin while it waits to be linked; it changes while it waits.
        let launcher = std::fs::read(paths::host(STATUS))
            .ok()
            .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok())
            .filter(Value::is_object)
            .unwrap_or_else(|| json!({}));
        let discovering = launcher.get("discovering") == Some(&json!(true));
        result.insert("discovering".into(), json!(discovering));
        if let Some(code) = launcher.get("one_time_passcode").and_then(Value::as_str) {
            if discovering && (1..=32).contains(&code.len()) && code.bytes().all(|byte| byte.is_ascii_alphanumeric()) {
                result.insert("link_code".into(), json!(code));
            }
        }
    }
    Value::Object(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn options_are_read_as_configparser_reads_them() {
        let ini = Ini::parse(
            "[DEFAULT]\nurl = https://default/\n[server]\nURL : http://a/ \nauth_token =\n  # comment\n\
             multi = one\n  two\n\n  three\n\n[other]\nx=1\n",
        );
        assert_eq!(ini.get("server", "url"), "http://a/");
        assert_eq!(ini.get("server", "auth_token"), "");
        assert_eq!(ini.get("server", "multi"), "one\ntwo\n\nthree");
        assert_eq!(ini.get("other", "url"), "https://default/");
        assert_eq!(ini.get("missing", "url"), "");
        assert_eq!(Ini::parse("no header\n[server]\nurl=x\n").get("server", "url"), "");
    }
}
