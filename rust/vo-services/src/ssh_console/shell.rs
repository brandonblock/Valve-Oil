//! The account a console shell runs as, its environment, the bash start-up that adds the prompt marks, and its history.

use std::ffi::CStr;
use std::fs;
use std::path::{Path, PathBuf};

use vo_common::paths;

/// The directory systemd makes for the unit (`RuntimeDirectory=vo-ssh-console`).
const RUNTIME_DIR: &str = "/run/vo-ssh-console";
const INTEGRATION: &str = "integration.bash";
const DEFAULT_PATH: &str = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin";
/// How many of the operator's history lines the page gets for its suggestions, and how long one may be.
const HISTORY_LINES: usize = 1000;
const HISTORY_LINE_MAX: usize = 300;
const HISTORY_READ_MAX: u64 = 1 << 20;

/// The user this service runs as, whose shell the console starts.
#[derive(Clone, Debug)]
pub struct Account {
    pub name: String,
    pub home: PathBuf,
    pub shell: String,
}

impl Account {
    /// This process's user, as the password database names it: its entry in `/etc/passwd` when there is one, else
    /// getpwuid(3). The home folder is a printer path, moved under the test root in the interface tests.
    pub fn current() -> Account {
        let (name, home, shell) = getpwuid();
        let passwd = fs::read_to_string(paths::host("/etc/passwd")).unwrap_or_default();
        let entry = passwd.lines().find_map(|line| {
            let fields: Vec<&str> = line.split(':').collect();
            (fields.len() >= 7 && fields[0] == name).then(|| (fields[5].to_string(), fields[6].to_string()))
        });
        let (home, shell) = entry.unwrap_or((home, shell));
        Account {
            name,
            home: paths::host(if home.is_empty() { "/" } else { &home }),
            shell: if shell.is_empty() { "/bin/bash".into() } else { shell },
        }
    }

    pub fn is_bash(&self) -> bool {
        Path::new(&self.shell).file_name().is_some_and(|name| name == "bash")
    }

    /// The shell's environment, as a login over SSH starts with; `/etc/profile` and the operator's files add the rest.
    pub fn environment(&self) -> Vec<(String, String)> {
        let inherited = |name: &str, fallback: &str| {
            std::env::var(name)
                .ok()
                .filter(|value| !value.is_empty())
                .unwrap_or_else(|| fallback.to_string())
        };
        vec![
            ("HOME".into(), self.home.to_string_lossy().into_owned()),
            ("USER".into(), self.name.clone()),
            ("LOGNAME".into(), self.name.clone()),
            ("SHELL".into(), self.shell.clone()),
            ("PATH".into(), inherited("PATH", DEFAULT_PATH)),
            ("LANG".into(), inherited("LANG", "C.UTF-8")),
            ("TERM".into(), "xterm-256color".into()),
            ("COLORTERM".into(), "truecolor".into()),
            ("TERM_PROGRAM".into(), "valve-oil".into()),
        ]
    }

    /// The program and arguments: bash with the start-up that adds the marks, or any other shell as a login shell.
    pub fn command(&self, integration: Option<&Path>) -> (String, Vec<String>) {
        match integration {
            Some(script) if self.is_bash() => (
                self.shell.clone(),
                vec!["--init-file".into(), script.to_string_lossy().into_owned(), "-i".into()],
            ),
            _ => (self.shell.clone(), vec!["-l".into()]),
        }
    }

    /// The operator's last distinct history lines, oldest first, for the page's suggestions.
    pub fn history(&self) -> Vec<String> {
        use std::io::{Read, Seek, SeekFrom};
        let Ok(mut file) = fs::File::open(self.home.join(".bash_history")) else {
            return Vec::new();
        };
        let length = file.metadata().map(|meta| meta.len()).unwrap_or(0);
        let _ = file.seek(SeekFrom::Start(length.saturating_sub(HISTORY_READ_MAX)));
        let mut bytes = Vec::new();
        if file.read_to_end(&mut bytes).is_err() {
            return Vec::new();
        }
        distinct_history(&String::from_utf8_lossy(&bytes))
    }
}

/// The last HISTORY_LINES distinct commands of a history file's text, oldest first, without bash's `#<time>` lines.
pub fn distinct_history(text: &str) -> Vec<String> {
    let mut seen = std::collections::HashSet::new();
    let mut lines = Vec::new();
    for line in text.lines().rev() {
        let line = line.trim();
        let timestamp = line.len() > 1 && line.starts_with('#') && line[1..].bytes().all(|byte| byte.is_ascii_digit());
        if line.is_empty() || timestamp || line.chars().count() > HISTORY_LINE_MAX || !seen.insert(line) {
            continue;
        }
        lines.push(line.to_string());
        if lines.len() == HISTORY_LINES {
            break;
        }
    }
    lines.reverse();
    lines
}

/// Write the bash start-up script and return its path, or None when it can't be written, so the shell starts
/// without the marks.
pub fn write_integration() -> Option<PathBuf> {
    let dir = paths::host(RUNTIME_DIR);
    fs::create_dir_all(&dir).ok()?;
    let path = dir.join(INTEGRATION);
    let profile = paths::host("/etc/profile");
    let text = integration_script(&profile.to_string_lossy());
    let temporary = dir.join(format!("{INTEGRATION}.tmp"));
    fs::write(&temporary, text).ok()?;
    fs::rename(&temporary, &path).ok()?;
    Some(path)
}

/// What a login shell runs, then the FinalTerm prompt marks (OSC 133) Valve Oil UI reads the command line between:
/// `A` before the prompt, `B` after it, `C` as a command starts, and `D;<status>` as it ends. They go around what the
/// operator's files set, not in place of it.
pub fn integration_script(profile: &str) -> String {
    let profile = shell_quote(profile);
    format!(
        r#"# Valve Oil's SSH console: a login shell's start-up, then the prompt marks the console reads.
if [ -r {profile} ]; then . {profile}; fi
for __vo_file in "$HOME/.bash_profile" "$HOME/.bash_login" "$HOME/.profile"; do
    if [ -r "$__vo_file" ]; then . "$__vo_file"; break; fi
done
unset __vo_file
__vo_status=0
__vo_prompted=
__vo_keep_status() {{ __vo_status=$?; }}
__vo_mark_prompt() {{
    if [ -n "$__vo_prompted" ]; then printf '\033]133;D;%s\007' "$__vo_status"; fi
    __vo_prompted=1
    printf '\033]133;A\007'
}}
PROMPT_COMMAND="__vo_keep_status${{PROMPT_COMMAND:+;$PROMPT_COMMAND}};__vo_mark_prompt"
PS1="$PS1\[\033]133;B\007\]"
PS0="${{PS0}}\033]133;C\007"
"#
    )
}

/// A word bash reads back as `text`.
fn shell_quote(text: &str) -> String {
    format!("'{}'", text.replace('\'', r"'\''"))
}

fn getpwuid() -> (String, String, String) {
    // SAFETY: getpwuid_r(3) fills the entry from the buffer it is given, which outlives the reads of its strings.
    unsafe {
        let mut entry: libc::passwd = std::mem::zeroed();
        let mut found: *mut libc::passwd = std::ptr::null_mut();
        let mut buffer = vec![0 as libc::c_char; 4096];
        let status = libc::getpwuid_r(
            libc::getuid(),
            &mut entry,
            buffer.as_mut_ptr(),
            buffer.len(),
            &mut found,
        );
        if status != 0 || found.is_null() {
            return (libc::getuid().to_string(), "/".into(), "/bin/bash".into());
        }
        let text = |pointer: *const libc::c_char| {
            if pointer.is_null() {
                String::new()
            } else {
                CStr::from_ptr(pointer).to_string_lossy().into_owned()
            }
        };
        (text(entry.pw_name), text(entry.pw_dir), text(entry.pw_shell))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn history_keeps_the_last_of_each_command_oldest_first() {
        let text = "ls\n#1733600000\ndf -h\nls\n\n  free -h  \ndf -h\n";
        assert_eq!(distinct_history(text), ["ls", "free -h", "df -h"]);
    }

    #[test]
    fn history_leaves_out_long_lines() {
        let long = "x".repeat(HISTORY_LINE_MAX + 1);
        assert_eq!(distinct_history(&format!("{long}\nuptime\n")), ["uptime"]);
    }

    #[test]
    fn the_start_up_adds_marks_around_the_operators_prompt() {
        let script = integration_script("/etc/profile");
        assert!(script.contains("if [ -r '/etc/profile' ]; then . '/etc/profile'; fi"));
        assert!(script.contains(r#"PS1="$PS1\[\033]133;B\007\]""#));
        assert!(script.contains(r#"PS0="${PS0}\033]133;C\007""#));
        assert!(
            script.contains(r#"PROMPT_COMMAND="__vo_keep_status${PROMPT_COMMAND:+;$PROMPT_COMMAND};__vo_mark_prompt""#)
        );
        assert_eq!(shell_quote("/a'b"), r"'/a'\''b'");
    }

    #[test]
    fn only_bash_gets_the_start_up() {
        let mut account = Account {
            name: "qidi".into(),
            home: "/home/qidi".into(),
            shell: "/bin/bash".into(),
        };
        let script = Path::new("/run/vo-ssh-console/integration.bash");
        assert_eq!(
            account.command(Some(script)).1,
            ["--init-file", "/run/vo-ssh-console/integration.bash", "-i"]
        );
        account.shell = "/usr/bin/zsh".into();
        assert_eq!(
            account.command(Some(script)),
            ("/usr/bin/zsh".to_string(), vec!["-l".to_string()])
        );
    }
}
