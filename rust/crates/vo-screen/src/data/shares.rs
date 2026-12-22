//! The network share, as the service on the printer has it (`vo-services shares` on 127.0.0.1:7139): whether one is set
//! up, the copy under way or last made, and why something failed, in VO UI's words (`ui/src/state/share-model.ts`,
//! `files.share`). It's set up in VO UI.

use super::files::{is_printable, natural_cmp, Entry, Listing};
use super::i18n::{text, Language};
use serde_json::Value;

pub const ADDRESS: &str = "127.0.0.1:7139";
/// Where the share's files are in Files, apart from every folder of the gcodes root.
pub const ROOT: &str = "//share";

/// The path on the share of a path in Files, or None for the printer's own files.
pub fn on_share(path: &str) -> Option<&str> {
    path.strip_prefix(ROOT).filter(|p| p.is_empty() || p.starts_with('/')).map(|p| p.trim_start_matches('/'))
}

/// A refusal or a copy's failure: the service's code, and the server's own words for one without a message.
#[derive(Clone, Debug, PartialEq)]
pub struct Failure {
    pub code: String,
    pub detail: String,
}

impl Failure {
    /// The printer's service didn't answer.
    pub fn no_service() -> Failure {
        Failure { code: "service".into(), detail: String::new() }
    }

    /// The service's refusal, or that something else answered.
    pub fn parse(v: &Value) -> Failure {
        match v["code"].as_str() {
            Some(code) => Failure { code: code.into(), detail: v["detail"].as_str().unwrap_or("").into() },
            None => Failure::no_service(),
        }
    }

    pub fn message(&self, language: Language) -> String {
        let message = match self.code.as_str() {
            "none" => "No network share is set up.",
            "printing" => "The share can’t be used while the printer is busy.",
            "waiting" => "The share is busy with something else. Try again in a moment.",
            "space" => "There isn’t enough free storage on the printer for this file.",
            "storage" => "The file couldn’t be saved on the printer.",
            "unreachable" => "The server doesn’t answer. Check its address, that it’s on, and that the printer’s network can reach it.",
            "signin" => "The server refused the printer. Check the user name, the password, and who may use the folder.",
            "notfound" => "The server doesn’t have this folder or file.",
            "lost" => "The server stopped answering.",
            "service" => "The printer’s network share service doesn’t answer.",
            _ => "The share couldn’t be used.",
        };
        let known = message != "The share couldn’t be used.";
        let message = text(language, message);
        match self.detail.as_str() {
            "" => message.into(),
            _ if known => message.into(),
            detail if matches!(language, Language::Chinese | Language::Japanese) => format!("{message}{detail}"),
            detail => format!("{message} {detail}"),
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum CopyState {
    Copying,
    Done,
    Failed(Failure),
}

/// The copy under way or last made.
#[derive(Clone, Debug, PartialEq)]
pub struct Copy {
    pub id: u64,
    /// On the share, and in the gcodes root once it's whole.
    pub path: String,
    pub file: String,
    /// None until the server said.
    pub size: Option<u64>,
    pub copied: u64,
    pub state: CopyState,
}

impl Copy {
    pub fn parse(v: &Value) -> Option<Copy> {
        Some(Copy {
            id: v["id"].as_u64()?,
            path: v["path"].as_str()?.into(),
            file: v["file"].as_str()?.into(),
            size: v["size"].as_u64(),
            copied: v["copied"].as_u64().unwrap_or(0),
            state: match v["state"].as_str() {
                Some("copying") => CopyState::Copying,
                Some("done") => CopyState::Done,
                _ => CopyState::Failed(Failure::parse(&v["failure"])),
            },
        })
    }
}

/// What the service last said.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Share {
    pub set: bool,
    pub copy: Option<Copy>,
}

impl Share {
    pub fn parse(v: &Value) -> Share {
        Share { set: v["share"].is_object(), copy: Copy::parse(&v["copy"]) }
    }

    pub fn copying(&self) -> Option<&Copy> {
        self.copy.as_ref().filter(|c| c.state == CopyState::Copying)
    }
}

/// A folder of the share as `list` answers it, at `path` in Files, and whether it holds more than was read.
pub fn parse_listing(path: &str, v: &Value) -> (Listing, bool) {
    let mut listing = Listing { path: path.into(), ..Listing::default() };
    for e in v["entries"].as_array().into_iter().flatten() {
        let Some(name) = e["name"].as_str() else { continue };
        let entry = Entry {
            name: name.into(),
            path: format!("{path}/{name}"),
            modified: e["modified"].as_f64().unwrap_or(0.0),
            size: e["size"].as_u64().unwrap_or(0),
        };
        if e["folder"] == true {
            listing.dirs.push(entry);
        } else if is_printable(name) {
            listing.files.push(entry);
        }
    }
    listing.dirs.sort_by(|a, b| natural_cmp(&a.name, &b.name));
    (listing, v["more"] == true)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn share_paths_are_apart_from_the_printers() {
        assert_eq!(on_share("//share"), Some(""));
        assert_eq!(on_share("//share/a b/c.gcode"), Some("a b/c.gcode"));
        assert_eq!(on_share("Share/c.gcode"), None);
        assert_eq!(on_share("//shared"), None);
        assert_eq!(on_share(""), None);
    }

    #[test]
    fn a_folder_has_its_folders_in_order_and_its_print_files() {
        let v = json!({"entries": [
            {"name": "b10", "folder": true, "size": 0, "modified": 5},
            {"name": "lid.gcode", "folder": false, "size": 2048, "modified": null},
            {"name": "b9", "folder": true, "size": 0, "modified": 5},
        ], "more": true});
        let (listing, more) = parse_listing("//share/x", &v);
        assert!(more);
        assert_eq!(listing.dirs.iter().map(|d| d.path.as_str()).collect::<Vec<_>>(), ["//share/x/b9", "//share/x/b10"]);
        assert_eq!((listing.files[0].path.as_str(), listing.files[0].size), ("//share/x/lid.gcode", 2048));
    }

    #[test]
    fn copies_and_refusals_are_read_as_the_service_sends_them() {
        let share = Share::parse(&json!({"share": {"kind": "smb"}, "copy": {"id": 3, "path": "a.gcode",
            "file": "Share/a.gcode", "size": null, "copied": 0, "state": "copying"}}));
        assert!(share.set && share.copying().is_some_and(|c| c.id == 3 && c.size.is_none()));
        let failed = Copy::parse(&json!({"id": 3, "path": "a.gcode", "file": "Share/a.gcode", "size": 1, "copied": 0,
            "state": "failed", "failure": {"code": "lost", "detail": "reset"}}))
        .unwrap();
        let CopyState::Failed(why) = failed.state else { panic!() };
        assert_eq!(why.message(Language::English), "The server stopped answering.");
        let other = Failure::parse(&json!({"error": "x", "code": "other", "detail": "STATUS_IO"}));
        assert_eq!(other.message(Language::English), "The share couldn’t be used. STATUS_IO");
        assert_eq!(Failure::parse(&json!({"error": "Bad Gateway"})), Failure::no_service());
        assert_eq!(Share::parse(&json!({"share": null, "copy": null})), Share::default());
    }

    #[test]
    fn every_refusal_is_translated() {
        for code in [
            "none",
            "printing",
            "waiting",
            "space",
            "storage",
            "unreachable",
            "signin",
            "notfound",
            "lost",
            "service",
            "other",
        ] {
            let failure = Failure { code: code.into(), detail: String::new() };
            let english = failure.message(Language::English);
            for language in
                [Language::Russian, Language::Hungarian, Language::Chinese, Language::Japanese, Language::French]
            {
                assert_ne!(failure.message(language), english, "{code} in {}", language.id());
            }
        }
    }
}
