//! Lists and reads a network share over SMB 2 and 3, NFS v3 and v4, or FTP, and never writes to it.
//!
//! Every call here may wait on the server for as long as it likes. The caller is a process of its own for one listing
//! or one copy, `vo-services share-worker`, which is ended at a time limit, and its connections with it
//! ([`sockets`]). Nothing here is meant for a process that has anything else to do.

mod ftp;
mod nfs;
mod smb;
mod sockets;

/// Files are read this much at a time, and a copy's progress is counted in it.
pub const CHUNK: usize = 64 * 1024;
/// A listing stops here and says there is more.
pub const MOST_ENTRIES: usize = 5000;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Smb,
    /// The NFS version, 3 or 4, or None to try 3 and then 4.
    Nfs(Option<u8>),
    Ftp,
}

/// Where a share is and how to sign in.
#[derive(Clone, PartialEq, Eq)]
pub struct Target {
    pub kind: Kind,
    pub host: String,
    pub port: Option<u16>,
    /// The folder the share is, `/`-separated. An SMB one starts with the share's name.
    pub folder: String,
    pub user: String,
    pub password: String,
}

/// Why a share couldn't be used.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Fault {
    /// Nothing at the address takes the connection.
    Unreachable(String),
    /// The server refuses the user name, the password, or the printer.
    SignIn(String),
    /// The server doesn't have the folder or file, or doesn't let this user see it.
    NotFound(String),
    /// The server stopped answering or closed the connection.
    Lost(String),
    Other(String),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Entry {
    pub name: String,
    pub folder: bool,
    pub size: u64,
    /// Seconds since the epoch, where the server says.
    pub modified: Option<i64>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Listing {
    pub entries: Vec<Entry>,
    /// The folder holds more than [`MOST_ENTRIES`].
    pub more: bool,
}

impl Listing {
    /// Adds a folder or a print file whose name can be used on the printer. False once the listing is full.
    fn add(&mut self, entry: Entry) -> bool {
        if entry.name.starts_with('.') || !is_plain_name(&entry.name) || !(entry.folder || is_print_file(&entry.name)) {
            return true;
        }
        if self.entries.len() >= MOST_ENTRIES {
            self.more = true;
            return false;
        }
        self.entries.push(entry);
        true
    }
}

/// Whether a name is one folder's or file's own: not `.` or `..`, without a slash or a control character, and short
/// enough for the printer's storage.
pub fn is_plain_name(name: &str) -> bool {
    !name.is_empty()
        && name != "."
        && name != ".."
        && name.len() <= 255
        && !name.chars().any(|c| c == '/' || c == '\\' || c.is_control())
}

/// Whether a name is a print file's, as Valve Oil UI's Files takes it (`printable` in ui/src/state/files.ts).
pub fn is_print_file(name: &str) -> bool {
    let name = name.to_lowercase();
    [".gcode", ".g", ".gco", ".gcode.3mf"]
        .iter()
        .any(|end| name.ends_with(end))
}

/// Whether a path is made of plain names, or empty for the share's own folder.
pub fn is_plain_path(path: &str) -> bool {
    path.is_empty() || path.split('/').all(is_plain_name)
}

/// An open share.
pub trait Share {
    /// The files and folders in a folder of the share, links left out.
    fn list(&mut self, folder: &str) -> Result<Listing, Fault>;
    /// Opens a file to read and gives its size and date.
    fn open(&mut self, file: &str) -> Result<(u64, Option<i64>), Fault>;
    /// Reads on in the open file. 0 at its end.
    fn read(&mut self, buffer: &mut [u8]) -> Result<usize, Fault>;
    /// Signs off.
    fn close(self: Box<Self>);
    /// The NFS version in use.
    fn version(&self) -> Option<u8> {
        None
    }
}

/// Connects and signs in.
pub fn open(target: &Target) -> Result<Box<dyn Share>, Fault> {
    match target.kind {
        Kind::Smb => smb::Smb::open(target).map(|share| Box::new(share) as Box<dyn Share>),
        Kind::Nfs(Some(version)) => nfs::Nfs::open(target, version).map(|share| Box::new(share) as Box<dyn Share>),
        Kind::Nfs(None) => match nfs::Nfs::open(target, 3) {
            Ok(share) => Ok(Box::new(share)),
            // Version 4's answer is the one to show: a server without version 3 says only that a service is missing.
            Err(_) => nfs::Nfs::open(target, 4).map(|share| Box::new(share) as Box<dyn Share>),
        },
        Kind::Ftp => ftp::Ftp::open(target).map(|share| Box::new(share) as Box<dyn Share>),
    }
}

/// `folder` and `path` joined, each without slashes at its ends.
fn join(folder: &str, path: &str) -> String {
    let parts = [folder.trim_matches('/'), path.trim_matches('/')];
    parts
        .into_iter()
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join("/")
}

/// The fault for an error number a C client gives, with its own words.
fn fault(errno: i32, text: String) -> Fault {
    match errno.abs() {
        // Not EPERM, which is 1, as the libraries also give -1 for an answer they can't make sense of.
        libc::EACCES => Fault::SignIn(text),
        libc::ENOENT | libc::ENOTDIR | libc::EISDIR => Fault::NotFound(text),
        libc::ECONNREFUSED | libc::EHOSTUNREACH | libc::ENETUNREACH | libc::EHOSTDOWN | libc::EADDRNOTAVAIL => {
            Fault::Unreachable(text)
        }
        libc::ETIMEDOUT | libc::ECONNRESET | libc::EPIPE | libc::EIO | libc::ENOTCONN | libc::ECONNABORTED => {
            Fault::Lost(text)
        }
        _ => Fault::Other(text),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_that_leave_a_folder_are_not_plain() {
        for name in ["", ".", "..", "a/b", "a\\b", "a\nb", "a\0b", &"x".repeat(256)] {
            assert!(!is_plain_name(name), "{name:?}");
        }
        for name in ["part.gcode", "Größe & test", "..a", "a..", "日本.gcode"] {
            assert!(is_plain_name(name), "{name:?}");
        }
        assert!(is_plain_path("") && is_plain_path("a/b.gcode"));
        assert!(!is_plain_path("/a") && !is_plain_path("a//b") && !is_plain_path("a/../b"));
    }

    #[test]
    fn a_listing_stops_when_full_and_leaves_out_hidden_names() {
        let mut listing = Listing::default();
        let entry = |name: &str| Entry {
            name: name.into(),
            folder: false,
            size: 1,
            modified: None,
        };
        for left_out in [".hidden.gcode", "a/b.gcode", "part.stl", "gcode"] {
            assert!(listing.add(entry(left_out)));
        }
        assert!(listing.entries.is_empty());
        for i in 0..MOST_ENTRIES {
            assert!(listing.add(entry(&format!("{i}.gcode"))));
        }
        assert!(!listing.more);
        assert!(!listing.add(entry("one more.gcode")));
        assert!(listing.more && listing.entries.len() == MOST_ENTRIES);
    }

    #[test]
    fn folders_and_paths_join() {
        assert_eq!(join("/prints/", "a/b"), "prints/a/b");
        assert_eq!(join("", "a"), "a");
        assert_eq!(join("prints", ""), "prints");
    }
}
