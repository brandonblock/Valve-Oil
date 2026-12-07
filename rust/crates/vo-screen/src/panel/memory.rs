//! Keeps the program's pages that the screen doesn't use out of its memory.
//!
//! The VO screen runs from `vo-services`, a program most of whose code is the other services'. The kernel maps the
//! program's pages around each one the screen runs (fault-around), and drawing every screen once after starting, so a
//! first tap doesn't wait, runs code a screen on show won't run again. Those pages stay in the page cache, shared with
//! the other services, but count in the screen's resident memory. [`trim_program`] drops them from this process with
//! `MADV_DONTNEED`; a page the screen runs again comes back from the page cache with a minor fault, without reading
//! the disk. Only the program's read-only mappings are dropped, and only those holding nothing but the file's own
//! bytes, so nothing the process wrote is lost.

/// Drops the program's read-only pages from this process. Returns the kilobytes that were resident in them.
#[cfg(target_os = "linux")]
pub fn trim_program() -> u64 {
    let Ok(exe) = std::fs::read_link("/proc/self/exe") else { return 0 };
    let Ok(smaps) = std::fs::read_to_string("/proc/self/smaps") else { return 0 };
    let exe = exe.to_string_lossy();
    let mut dropped = 0;
    for (range, perms, path, rss, anonymous) in mappings(&smaps) {
        if path != exe || perms.contains('w') || anonymous != 0 || rss == 0 {
            continue;
        }
        let Some((start, end)) = range.split_once('-') else { continue };
        let (Ok(start), Ok(end)) = (usize::from_str_radix(start, 16), usize::from_str_radix(end, 16)) else {
            continue;
        };
        // SAFETY: the range is one of this process's own read-only, file-backed mappings holding only the file's
        // bytes; MADV_DONTNEED unmaps its pages, and the next access maps them again from the file.
        if unsafe { libc::madvise(start as *mut libc::c_void, end - start, libc::MADV_DONTNEED) } == 0 {
            dropped += rss;
        }
    }
    dropped
}

#[cfg(not(target_os = "linux"))]
pub fn trim_program() -> u64 {
    0
}

/// Each mapping in `/proc/self/smaps`: its address range, permissions, path, and its `Rss` and `Anonymous` in kB.
#[cfg_attr(not(target_os = "linux"), allow(dead_code))]
fn mappings(smaps: &str) -> Vec<(&str, &str, &str, u64, u64)> {
    let mut out: Vec<(&str, &str, &str, u64, u64)> = Vec::new();
    for line in smaps.lines() {
        let mut words = line.split_whitespace();
        let first = words.next().unwrap_or("");
        if first.contains('-') && !first.ends_with(':') {
            let perms = words.next().unwrap_or("");
            let path = words.nth(3).unwrap_or("");
            out.push((first, perms, path, 0, 0));
        } else if let Some(last) = out.last_mut() {
            let kb = words.next().and_then(|v| v.parse::<u64>().ok()).unwrap_or(0);
            match first {
                "Rss:" => last.3 = kb,
                "Anonymous:" => last.4 = kb,
                _ => {}
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_each_mapping() {
        let smaps = "\
00400000-00800000 r-xp 00000000 b3:05 1234 /usr/local/lib/valve-oil/vo-services
Size:               4096 kB
Rss:                2048 kB
Anonymous:             0 kB
00800000-00810000 rw-p 00400000 b3:05 1234 /usr/local/lib/valve-oil/vo-services
Rss:                  64 kB
Anonymous:            60 kB
7f000000-7f100000 rw-s 00000000 00:06 99 /dev/fb0
Rss:                   0 kB
Anonymous:             0 kB
";
        let m = mappings(smaps);
        assert_eq!(m.len(), 3);
        assert_eq!(m[0], ("00400000-00800000", "r-xp", "/usr/local/lib/valve-oil/vo-services", 2048, 0));
        assert_eq!(m[1].4, 60);
        assert_eq!(m[2].2, "/dev/fb0");
    }
}
