//! Where a copy goes: an unnamed file while it isn't whole, and then `gcodes/Share/<folder>/<name>`.
//!
//! The kernel frees an unnamed file (`O_TMPFILE`) when the last process using it ends or the power goes, so a copy that
//! stops leaves nothing to clean up. A whole one is linked into Valve Oil's cache folder and renamed from there, as
//! Moonraker reads the metadata of a file moved into `gcodes` and not of one linked into it.

use std::ffi::CString;
use std::fs::{self, File};
use std::io;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

/// The folder in `gcodes` that copies go to.
pub const FOLDER: &str = "Share";

pub struct Place {
    pub gcodes: PathBuf,
    /// A folder of the service's own on the same storage, empty but for the moment a copy moves through it.
    pub passing: PathBuf,
}

/// A copy that isn't whole yet.
pub struct Partial {
    pub file: File,
    #[cfg(not(target_os = "linux"))]
    path: PathBuf,
}

#[cfg(not(target_os = "linux"))]
impl Drop for Partial {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.path);
    }
}

fn c_string(name: &std::ffi::OsStr) -> io::Result<CString> {
    CString::new(name.as_bytes()).map_err(io::Error::other)
}

fn checked(result: libc::c_int) -> io::Result<libc::c_int> {
    match result {
        -1 => Err(io::Error::last_os_error()),
        result => Ok(result),
    }
}

/// The folder `name` in `folder`, never through a link, made first with `make`.
fn step(folder: &File, name: &str, make: bool) -> io::Result<File> {
    let name = CString::new(name)?;
    // SAFETY: the descriptor is open, the name outlives the calls, and the descriptor returned is owned by nothing else.
    unsafe {
        if make && libc::mkdirat(folder.as_raw_fd(), name.as_ptr(), 0o755) != 0 {
            let error = io::Error::last_os_error();
            if error.kind() != io::ErrorKind::AlreadyExists {
                return Err(error);
            }
        }
        let flags = libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC;
        let fd = checked(libc::openat(folder.as_raw_fd(), name.as_ptr(), flags))?;
        Ok(File::from(OwnedFd::from_raw_fd(fd)))
    }
}

impl Place {
    /// Remove what a power cut between the link and the rename left.
    pub fn clean(&self) {
        for entry in fs::read_dir(&self.passing).into_iter().flatten().flatten() {
            let _ = fs::remove_file(entry.path());
        }
    }

    /// Where a file of the share is on the printer, relative to `gcodes`.
    pub fn name(path: &str) -> String {
        format!("{FOLDER}/{path}")
    }

    /// The folder a file of the share goes to, and the file's name.
    fn folder<'a>(&self, path: &'a str, make: bool) -> io::Result<(File, &'a str)> {
        if !vo_share::is_plain_path(path) || path.is_empty() {
            return Err(io::Error::other("not a file of the share"));
        }
        let mut folder = step(&File::open(&self.gcodes)?, FOLDER, make)?;
        let mut names = path.split('/').peekable();
        loop {
            let name = names.next().unwrap_or("");
            if names.peek().is_none() {
                return Ok((folder, name));
            }
            folder = step(&folder, name, make)?;
        }
    }

    /// Whether the printer has this file with the size and date it has on the share.
    pub fn has(&self, path: &str, size: u64, modified: Option<i64>) -> bool {
        let Ok((folder, name)) = self.folder(path, false) else {
            return false;
        };
        let Ok(name) = CString::new(name) else {
            return false;
        };
        // SAFETY: the descriptor is open, the name outlives the call, and the descriptor returned is owned by nothing
        // else. O_NONBLOCK keeps something other than a file from being waited for.
        let file = unsafe {
            let flags = libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_CLOEXEC | libc::O_NONBLOCK;
            match libc::openat(folder.as_raw_fd(), name.as_ptr(), flags) {
                -1 => return false,
                fd => File::from(OwnedFd::from_raw_fd(fd)),
            }
        };
        file.metadata()
            .is_ok_and(|had| had.is_file() && had.len() == size && Some(had.mtime()) == modified)
    }

    /// The free space on the printer's storage, for the printer's user.
    pub fn free(&self) -> io::Result<u64> {
        let path = c_string(self.gcodes.as_os_str())?;
        // SAFETY: the path and the struct outlive the call, which fills the struct.
        unsafe {
            let mut stat: libc::statvfs = std::mem::zeroed();
            checked(libc::statvfs(path.as_ptr(), &mut stat))?;
            #[allow(clippy::unnecessary_cast)]
            Ok(stat.f_bavail as u64 * stat.f_frsize as u64)
        }
    }

    #[cfg(target_os = "linux")]
    pub fn partial(&self) -> io::Result<Partial> {
        use std::os::unix::fs::OpenOptionsExt;
        fs::create_dir_all(&self.passing)?;
        let file = File::options()
            .write(true)
            .custom_flags(libc::O_TMPFILE)
            .mode(0o644)
            .open(&self.passing)?;
        Ok(Partial { file })
    }

    /// Development machines have no unnamed files, so this one has a name.
    #[cfg(not(target_os = "linux"))]
    pub fn partial(&self) -> io::Result<Partial> {
        fs::create_dir_all(&self.passing)?;
        let path = self.passing.join("partial");
        let file = File::options().write(true).create(true).truncate(true).open(&path)?;
        Ok(Partial { file, path })
    }

    /// Put a whole copy where the printer's files are, with the date it has on the share, in place of an older one.
    pub fn publish(&self, partial: &Partial, path: &str, modified: Option<i64>) -> io::Result<()> {
        if let Some(modified) = modified {
            let time = std::time::UNIX_EPOCH
                .checked_add(std::time::Duration::from_secs(u64::try_from(modified).unwrap_or(0)))
                .unwrap_or(std::time::UNIX_EPOCH);
            partial.file.set_modified(time)?;
        }
        partial.file.sync_all()?;
        let (folder, name) = self.folder(path, true)?;
        let whole = self.passing.join("whole");
        let _ = fs::remove_file(&whole);
        link(partial, &whole)?;
        let (from, to) = (c_string(whole.as_os_str())?, CString::new(name)?);
        // SAFETY: the descriptor is open and the names outlive the call. A link at the destination is replaced itself.
        let moved = checked(unsafe { libc::renameat(libc::AT_FDCWD, from.as_ptr(), folder.as_raw_fd(), to.as_ptr()) });
        if moved.is_err() {
            let _ = fs::remove_file(&whole);
        }
        moved?;
        folder.sync_all()
    }
}

#[cfg(target_os = "linux")]
fn link(partial: &Partial, to: &Path) -> io::Result<()> {
    let from = CString::new(format!("/proc/self/fd/{}", partial.file.as_raw_fd()))?;
    let to = c_string(to.as_os_str())?;
    // SAFETY: both names outlive the call.
    checked(unsafe {
        libc::linkat(
            libc::AT_FDCWD,
            from.as_ptr(),
            libc::AT_FDCWD,
            to.as_ptr(),
            libc::AT_SYMLINK_FOLLOW,
        )
    })
    .map(drop)
}

#[cfg(not(target_os = "linux"))]
fn link(partial: &Partial, to: &Path) -> io::Result<()> {
    fs::hard_link(&partial.path, to)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::os::unix::fs::symlink;

    fn place(name: &str) -> (PathBuf, Place) {
        let root = std::env::temp_dir().join(format!("vo-shares-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("gcodes")).unwrap();
        let place = Place {
            gcodes: root.join("gcodes"),
            passing: root.join("passing"),
        };
        (root, place)
    }

    fn put(place: &Place, path: &str, text: &[u8]) -> io::Result<()> {
        let mut partial = place.partial()?;
        partial.file.write_all(text)?;
        place.publish(&partial, path, Some(1_700_000_000))
    }

    #[test]
    fn a_whole_copy_appears_with_its_date_and_replaces_an_older_one() {
        let (root, place) = place("whole");
        put(&place, "a/Größe.gcode", b"G28").unwrap();
        let path = place.gcodes.join("Share/a/Größe.gcode");
        assert_eq!(fs::read(&path).unwrap(), b"G28");
        assert!(place.has("a/Größe.gcode", 3, Some(1_700_000_000)));
        assert!(!place.has("a/Größe.gcode", 4, Some(1_700_000_000)));
        assert!(!place.has("a/Größe.gcode", 3, Some(1_700_000_001)));
        // A server that gives no date can't say that a file is the same.
        assert!(!place.has("a/Größe.gcode", 3, None));
        put(&place, "a/Größe.gcode", b"G28 X").unwrap();
        assert_eq!(fs::read(&path).unwrap(), b"G28 X");
        assert_eq!(fs::read_dir(&place.passing).unwrap().count(), 0);
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_partial_copy_leaves_nothing() {
        let (root, place) = place("partial");
        let mut partial = place.partial().unwrap();
        partial.file.write_all(b"G28").unwrap();
        drop(partial);
        assert_eq!(fs::read_dir(&place.passing).unwrap().count(), 0);
        assert_eq!(fs::read_dir(&place.gcodes).unwrap().count(), 0);
        fs::write(place.passing.join("whole"), "left by a power cut").unwrap();
        place.clean();
        assert_eq!(fs::read_dir(&place.passing).unwrap().count(), 0);
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn nothing_is_put_outside_the_share_folder() {
        let (root, place) = place("outside");
        let outside = root.join("outside");
        fs::create_dir_all(&outside).unwrap();
        for path in [
            "",
            "../a.gcode",
            "a/../../a.gcode",
            "/a.gcode",
            "a//b.gcode",
            "a\nb.gcode",
            ".",
        ] {
            assert!(put(&place, path, b"x").is_err(), "{path:?}");
        }
        // A link in the way isn't followed, whether it stands for a folder, the file, or the Share folder.
        fs::create_dir_all(place.gcodes.join("Share")).unwrap();
        symlink(&outside, place.gcodes.join("Share/link")).unwrap();
        assert!(put(&place, "link/a.gcode", b"x").is_err());
        fs::write(outside.join("kept"), "kept").unwrap();
        symlink(outside.join("kept"), place.gcodes.join("Share/b.gcode")).unwrap();
        put(&place, "b.gcode", b"x").unwrap();
        assert_eq!(fs::read(outside.join("kept")).unwrap(), b"kept");
        assert!(!place.gcodes.join("Share/b.gcode").is_symlink());
        fs::remove_dir_all(place.gcodes.join("Share")).unwrap();
        symlink(&outside, place.gcodes.join("Share")).unwrap();
        assert!(put(&place, "a.gcode", b"x").is_err());
        assert_eq!(fs::read_dir(&outside).unwrap().count(), 1);
        assert_eq!(fs::read_dir(&place.passing).unwrap().count(), 0);
        fs::remove_dir_all(&root).unwrap();
    }
}
