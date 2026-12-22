//! FTP, as much of it as listing a folder and reading a file takes (RFC 959, 2428, and 3659).

use std::io::{BufRead, BufReader, ErrorKind, Read, Write};
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::{sockets, Entry, Fault, Listing, Share, Target};

/// The longest line and the most lines taken for one answer.
const MOST_LINE: u64 = 8 * 1024;
const MOST_LINES: usize = 200;

pub struct Ftp {
    control: BufReader<TcpStream>,
    peer: SocketAddr,
    folder: String,
    /// The server lists folders in the form meant for programs.
    machine_lists: bool,
    /// The file opened, until reading it starts.
    wanted: Option<String>,
    file: Option<TcpStream>,
}

struct Reply {
    code: u16,
    text: String,
}

fn lost(error: std::io::Error) -> Fault {
    match error.kind() {
        ErrorKind::ConnectionRefused | ErrorKind::HostUnreachable | ErrorKind::NetworkUnreachable => {
            Fault::Unreachable(error.to_string())
        }
        _ => Fault::Lost(error.to_string()),
    }
}

impl Reply {
    fn fault(self) -> Fault {
        let text = format!("{} {}", self.code, self.text);
        match self.code {
            430 | 530 | 532 => Fault::SignIn(text),
            421 | 425 | 426 => Fault::Lost(text),
            450 | 550 | 553 => Fault::NotFound(text),
            _ => Fault::Other(text),
        }
    }
}

impl Ftp {
    pub fn open(target: &Target) -> Result<Ftp, Fault> {
        let addresses = (target.host.as_str(), target.port.unwrap_or(21))
            .to_socket_addrs()
            .map_err(|error| Fault::Unreachable(error.to_string()))?;
        let mut failed = Fault::Unreachable("the name has no address".into());
        for peer in addresses {
            match sockets::connect(peer) {
                Ok(stream) => return Ftp::sign_in(stream, peer, target),
                Err(error) => failed = lost(error),
            }
        }
        Err(failed)
    }

    fn sign_in(stream: TcpStream, peer: SocketAddr, target: &Target) -> Result<Ftp, Fault> {
        let mut ftp = Ftp {
            control: BufReader::new(stream),
            peer,
            folder: target.folder.trim_end_matches('/').to_string(),
            machine_lists: false,
            wanted: None,
            file: None,
        };
        ftp.expect(&[220])?;
        let user = if target.user.is_empty() {
            "anonymous"
        } else {
            &target.user
        };
        let mut reply = ftp.ask(&format!("USER {user}"))?;
        if reply.code == 331 {
            reply = ftp.ask(&format!("PASS {}", target.password))?;
        }
        if !matches!(reply.code, 230 | 202) {
            return Err(reply.fault());
        }
        let features = ftp.ask("FEAT")?;
        // RFC 3659 has a server name MLST for both commands.
        ftp.machine_lists = features.code == 211 && features.text.to_ascii_uppercase().contains("MLST");
        // Servers that don't know it send UTF-8 names anyway or can't.
        ftp.ask("OPTS UTF8 ON")?;
        ftp.command("TYPE I", &[200])?;
        Ok(ftp)
    }

    fn answer(&mut self) -> Result<Reply, Fault> {
        let mut lines = Vec::new();
        let mut code = String::new();
        while lines.len() < MOST_LINES {
            let mut line = Vec::new();
            (&mut self.control)
                .take(MOST_LINE)
                .read_until(b'\n', &mut line)
                .map_err(lost)?;
            if line.last() != Some(&b'\n') {
                return Err(Fault::Lost("the server closed the connection".into()));
            }
            let line = String::from_utf8_lossy(&line).trim_end().to_string();
            if lines.is_empty() {
                code = line.chars().take(3).collect();
            }
            // An answer of several lines starts with `code-` and ends with `code `.
            let last = line.starts_with(&code) && line.as_bytes().get(3) != Some(&b'-');
            let text = line.strip_prefix(&code).unwrap_or(&line);
            lines.push(text.trim_start_matches(['-', ' ']).to_string());
            if last {
                let code = code
                    .parse()
                    .map_err(|_| Fault::Other("the server doesn't speak FTP".into()))?;
                return Ok(Reply {
                    code,
                    text: lines.join("\n"),
                });
            }
        }
        Err(Fault::Other("the server's answer doesn't end".into()))
    }

    fn expect(&mut self, codes: &[u16]) -> Result<Reply, Fault> {
        let reply = self.answer()?;
        match codes.contains(&reply.code) {
            true => Ok(reply),
            false => Err(reply.fault()),
        }
    }

    fn ask(&mut self, command: &str) -> Result<Reply, Fault> {
        // A line break in a name or password would start another command.
        if command.chars().any(char::is_control) {
            return Err(Fault::Other("a name holds a control character".into()));
        }
        self.control
            .get_mut()
            .write_all(format!("{command}\r\n").as_bytes())
            .map_err(lost)?;
        self.answer()
    }

    fn command(&mut self, command: &str, codes: &[u16]) -> Result<Reply, Fault> {
        let reply = self.ask(command)?;
        match codes.contains(&reply.code) {
            true => Ok(reply),
            false => Err(reply.fault()),
        }
    }

    /// A second connection, to the same server whatever address it names, and the command that sends over it.
    fn transfer(&mut self, command: &str) -> Result<TcpStream, Fault> {
        let extended = self.ask("EPSV")?;
        let port = match extended.code {
            229 => extended_port(&extended.text),
            _ => passive_port(&self.command("PASV", &[227])?.text),
        };
        let port = port.ok_or_else(|| Fault::Other("the server names no port to read from".into()))?;
        let stream = sockets::connect(SocketAddr::new(self.peer.ip(), port)).map_err(lost)?;
        self.command(command, &[125, 150])?;
        Ok(stream)
    }

    /// A path of the share as the server takes it. A folder that starts with a slash is from the server's top, and
    /// another from where the sign-in lands.
    fn path(&self, path: &str) -> String {
        match (self.folder.as_str(), path) {
            ("", "") => String::new(),
            (folder, "") => folder.to_string(),
            ("", path) => path.to_string(),
            (folder, path) => format!("{folder}/{path}"),
        }
    }
}

impl Share for Ftp {
    fn list(&mut self, folder: &str) -> Result<Listing, Fault> {
        let path = self.path(folder);
        if !path.is_empty() {
            self.command(&format!("CWD {path}"), &[250, 200])?;
        }
        let machine = self.machine_lists;
        let mut lines = BufReader::new(self.transfer(if machine { "MLSD" } else { "LIST" })?);
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |time| time.as_secs() as i64);
        let mut listing = Listing::default();
        loop {
            let mut line = Vec::new();
            if (&mut lines)
                .take(MOST_LINE)
                .read_until(b'\n', &mut line)
                .map_err(lost)?
                == 0
            {
                break;
            }
            let Ok(line) = std::str::from_utf8(&line) else {
                continue;
            };
            let line = line.trim_end_matches(['\r', '\n']);
            let entry = if machine {
                machine_entry(line)
            } else {
                unix_entry(line, now).or_else(|| dos_entry(line))
            };
            if entry.is_some_and(|entry| !listing.add(entry)) {
                // The rest is left unread, and the server is told by the closed connection.
                return Ok(listing);
            }
        }
        drop(lines);
        self.expect(&[226, 250])?;
        Ok(listing)
    }

    fn open(&mut self, file: &str) -> Result<(u64, Option<i64>), Fault> {
        let path = self.path(file);
        let size = self.command(&format!("SIZE {path}"), &[213])?.text;
        let size = size
            .trim()
            .parse()
            .map_err(|_| Fault::Other("the server doesn't say how big the file is".into()))?;
        let dated = self.ask(&format!("MDTM {path}"))?;
        let modified = (dated.code == 213).then(|| stamp(&dated.text)).flatten();
        self.wanted = Some(path);
        Ok((size, modified))
    }

    fn read(&mut self, buffer: &mut [u8]) -> Result<usize, Fault> {
        if let Some(path) = self.wanted.take() {
            self.file = Some(self.transfer(&format!("RETR {path}"))?);
        }
        let Some(file) = self.file.as_mut() else {
            return Ok(0);
        };
        let got = file.read(buffer).map_err(lost)?;
        if got == 0 && !buffer.is_empty() {
            self.file = None;
            self.expect(&[226, 250])?;
        }
        Ok(got)
    }

    fn close(mut self: Box<Self>) {
        self.file = None;
        let _ = self.ask("QUIT");
    }
}

/// The port in `Entering Extended Passive Mode (|||6446|)`.
fn extended_port(text: &str) -> Option<u16> {
    text.split_once("|||")?.1.split_once('|')?.0.parse().ok()
}

/// The port in `Entering Passive Mode (192,168,1,2,25,46)`.
fn passive_port(text: &str) -> Option<u16> {
    let inside = text.split_once('(').map_or(text, |(_, rest)| rest);
    let numbers: Vec<u16> = inside
        .split(|c: char| !c.is_ascii_digit())
        .filter(|part| !part.is_empty())
        .map_while(|part| part.parse::<u8>().ok().map(u16::from))
        .collect();
    (numbers.len() >= 6).then(|| numbers[4] * 256 + numbers[5])
}

/// Days from 1970-01-01 to a date (Howard Hinnant's `days_from_civil`).
fn days(year: i64, month: i64, day: i64) -> i64 {
    let year = if month <= 2 { year - 1 } else { year };
    let era = year.div_euclid(400);
    let of_era = year - era * 400;
    let of_year = (153 * ((month + 9) % 12) + 2) / 5 + day - 1;
    era * 146_097 + of_era * 365 + of_era / 4 - of_era / 100 + of_year - 719_468
}

fn seconds(date: [i64; 3], time: [i64; 3]) -> Option<i64> {
    let sound = (1970..=9999).contains(&date[0])
        && (1..=12).contains(&date[1])
        && (1..=31).contains(&date[2])
        && (0..24).contains(&time[0])
        && (0..60).contains(&time[1])
        && (0..=60).contains(&time[2]);
    sound.then(|| days(date[0], date[1], date[2]) * 86_400 + time[0] * 3600 + time[1] * 60 + time[2])
}

/// `YYYYMMDDHHMMSS`, in UTC, with or without a fraction.
fn stamp(text: &str) -> Option<i64> {
    let digits = text.trim().get(..14)?;
    let number = |from: usize, to: usize| digits.get(from..to)?.parse::<i64>().ok();
    seconds(
        [number(0, 4)?, number(4, 6)?, number(6, 8)?],
        [number(8, 10)?, number(10, 12)?, number(12, 14)?],
    )
}

/// `type=file;size=12;modify=20261222150000; name`.
fn machine_entry(line: &str) -> Option<Entry> {
    let (facts, name) = line.split_once(' ')?;
    let mut entry = Entry {
        name: name.to_string(),
        folder: false,
        size: 0,
        modified: None,
    };
    let mut known = false;
    for (fact, value) in facts.split(';').filter_map(|fact| fact.split_once('=')) {
        match fact.to_ascii_lowercase().as_str() {
            "type" if value.eq_ignore_ascii_case("file") => known = true,
            "type" if value.eq_ignore_ascii_case("dir") => {
                known = true;
                entry.folder = true;
            }
            "size" => entry.size = value.parse().unwrap_or(0),
            "modify" => entry.modified = stamp(value),
            _ => {}
        }
    }
    known.then_some(entry)
}

/// The first `count` words of a line and what follows them, whose own spaces are kept.
fn words(line: &str, count: usize) -> Option<(Vec<&str>, &str)> {
    let mut rest = line;
    let mut found = Vec::new();
    for _ in 0..count {
        rest = rest.trim_start_matches(' ');
        let end = rest.find(' ')?;
        found.push(&rest[..end]);
        rest = &rest[end..];
    }
    Some((found, rest.strip_prefix(' ')?))
}

/// `-rw-r--r-- 1 user group 1234 Dec 22 15:04 name`, or a year in the time's place. Links are left out.
fn unix_entry(line: &str, now: i64) -> Option<Entry> {
    const MONTHS: [&str; 12] = [
        "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    ];
    let folder = match line.chars().next()? {
        '-' => false,
        'd' => true,
        _ => return None,
    };
    let (fields, name) = words(line, 8)?;
    let size = fields[4].parse().ok()?;
    let month = MONTHS.iter().position(|month| fields[5].eq_ignore_ascii_case(month))? as i64 + 1;
    let day = fields[6].parse().ok()?;
    let modified = match fields[7].split_once(':') {
        None => seconds([fields[7].parse().ok()?, month, day], [0; 3]),
        // A time in the year's place means the last 12 months. A day's room is for the server's time zone.
        Some((hour, minute)) => {
            let time = [hour.parse().ok()?, minute.parse().ok()?, 0];
            let year = (1970..).find(|year| days(year + 1, 1, 1) * 86_400 > now)?;
            [year + 1, year, year - 1]
                .into_iter()
                .filter_map(|year| seconds([year, month, day], time))
                .find(|at| *at <= now + 86_400)
        }
    };
    Some(Entry {
        name: name.to_string(),
        folder,
        size,
        modified,
    })
}

/// `12-22-26  03:04PM  <DIR>  name`, as Windows' server lists.
fn dos_entry(line: &str) -> Option<Entry> {
    let (fields, name) = words(line, 3)?;
    let date: Vec<i64> = fields[0].split('-').map_while(|part| part.parse().ok()).collect();
    let [month, day, year] = date[..] else {
        return None;
    };
    let year = match year {
        0..=69 => 2000 + year,
        70..=99 => 1900 + year,
        _ => year,
    };
    let clock = fields[1].to_ascii_uppercase();
    let (hour, minute) = clock.trim_end_matches(['A', 'P', 'M']).split_once(':')?;
    let hour: i64 = hour.parse().ok()?;
    let hour = match (clock.ends_with("PM"), clock.ends_with("AM")) {
        (true, _) => hour % 12 + 12,
        (_, true) => hour % 12,
        _ => hour,
    };
    let folder = fields[2].eq_ignore_ascii_case("<DIR>");
    let size = if folder { 0 } else { fields[2].parse().ok()? };
    let modified = seconds([year, month, day], [hour, minute.parse().ok()?, 0]);
    Some(Entry {
        name: name.trim_start().to_string(),
        folder,
        size,
        modified,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread;

    /// 2026-12-22 15:00:00 UTC.
    const NOW: i64 = 1_797_951_600;

    #[test]
    fn dates() {
        assert_eq!(stamp("20261222150000"), Some(NOW));
        assert_eq!(stamp("20261222150000.123"), Some(NOW));
        assert_eq!(stamp("20261322150000"), None);
        assert_eq!(stamp("nonsense"), None);
    }

    #[test]
    fn unix_listings() {
        let entry = unix_entry(
            "-rw-r--r--    1 1000     1000     41943040 Dec 22 14:00 two  words.gcode",
            NOW,
        )
        .unwrap();
        assert_eq!(
            (entry.name.as_str(), entry.size, entry.folder),
            ("two  words.gcode", 41_943_040, false)
        );
        assert_eq!(entry.modified, Some(NOW - 3600));
        let last_year = unix_entry("drwxr-xr-x 2 a b 4096 Dec 30 15:00 old", NOW).unwrap();
        assert!(last_year.folder);
        assert_eq!(last_year.modified, stamp("20251230150000"));
        assert_eq!(
            unix_entry("-rw-r--r-- 1 a b 1 Jan  5  2020 x", NOW).unwrap().modified,
            stamp("20200105000000")
        );
        assert_eq!(unix_entry("lrwxrwxrwx 1 a b 1 Jan  5  2020 x -> /etc", NOW), None);
        assert_eq!(unix_entry("total 12", NOW), None);
    }

    #[test]
    fn windows_listings() {
        let file = dos_entry("12-22-26  03:04PM                 1234 part one.gcode").unwrap();
        assert_eq!(
            (file.name.as_str(), file.size, file.folder),
            ("part one.gcode", 1234, false)
        );
        assert_eq!(file.modified, stamp("20261222150400"));
        assert!(
            dos_entry("01-02-2026  12:00AM       <DIR>          parts")
                .unwrap()
                .folder
        );
        assert_eq!(dos_entry("garbage"), None);
    }

    #[test]
    fn machine_listings() {
        let file = machine_entry("Type=file;Size=12;Modify=20261222150000;UNIX.mode=0644; a b.gcode").unwrap();
        assert_eq!(
            file,
            Entry {
                name: "a b.gcode".into(),
                folder: false,
                size: 12,
                modified: Some(NOW)
            }
        );
        assert_eq!(machine_entry("type=cdir;modify=20261222150000; ."), None);
        assert_eq!(machine_entry("type=OS.unix=slink:/etc; link"), None);
    }

    #[test]
    fn ports() {
        assert_eq!(extended_port("Entering Extended Passive Mode (|||6446|)"), Some(6446));
        assert_eq!(passive_port("Entering Passive Mode (192,168,1,2,25,46)."), Some(6446));
        assert_eq!(passive_port("Entering Passive Mode (1,2,3)"), None);
    }

    fn target(port: u16, password: &str) -> Target {
        Target {
            kind: crate::Kind::Ftp,
            host: "127.0.0.1".into(),
            port: Some(port),
            folder: "prints".into(),
            user: "qidi".into(),
            password: password.into(),
        }
    }

    /// A server that sends each answer after the line before it, and gives back what it was sent.
    fn server(answers: &'static [&'static str]) -> (u16, thread::JoinHandle<Vec<String>>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let served = thread::spawn(move || {
            let mut stream = BufReader::new(listener.accept().unwrap().0);
            let mut asked = Vec::new();
            for answer in answers {
                stream.get_mut().write_all(answer.as_bytes()).unwrap();
                let mut line = String::new();
                if stream.read_line(&mut line).unwrap_or(0) == 0 {
                    break;
                }
                asked.push(line.trim_end().to_string());
            }
            asked
        });
        (port, served)
    }

    #[test]
    fn a_refused_password_is_a_sign_in_fault() {
        let _one = sockets::ONE_USE.lock().unwrap();
        let (port, served) = server(&["220-Hello\r\n220 there\r\n", "331 Password\r\n", "530 Wrong\r\n"]);
        assert_eq!(
            Ftp::open(&target(port, "pass")).err(),
            Some(Fault::SignIn("530 Wrong".into()))
        );
        assert_eq!(served.join().unwrap(), ["USER qidi", "PASS pass"]);
    }

    #[test]
    fn a_line_break_never_reaches_the_server() {
        let _one = sockets::ONE_USE.lock().unwrap();
        let (port, served) = server(&["220 Hello\r\n", "331 Password\r\n", "230 In\r\n"]);
        assert!(matches!(
            Ftp::open(&target(port, "a\r\nDELE x")).err(),
            Some(Fault::Other(_))
        ));
        assert_eq!(served.join().unwrap(), ["USER qidi"]);
    }
}
