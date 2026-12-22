//! Running a command to completion with a time limit, as Python's `subprocess.run(..., capture_output=True,
//! timeout=...)` does.

use std::io::{self, Read};
use std::os::fd::{AsRawFd, OwnedFd};
use std::path::Path;
use std::process::{Child, Command, ExitStatus, Stdio};
use std::thread;
use std::time::{Duration, Instant};

/// What a finished command printed and how it ended.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Output {
    /// The exit status, or None when a signal ended it or it ran out of time.
    pub status: Option<i32>,
    pub stdout: String,
    pub stderr: String,
    /// Whether it outlived its time limit and was killed.
    pub timed_out: bool,
}

impl Output {
    pub fn success(&self) -> bool {
        self.status == Some(0)
    }
}

/// Run `program` with `args`, no standard input, and its output captured, killing it after `timeout`.
/// An error means it couldn't be started.
pub fn run(program: &Path, args: &[&str], timeout: Duration) -> io::Result<Output> {
    run_in(program, args, None, None, timeout)
}

/// As [`run`], in `cwd` when given, and with `input` on its standard input, as Python's `subprocess.run(...,
/// input=..., cwd=...)`. The input is written from a thread of its own, and a command that stops reading it early
/// isn't an error.
pub fn run_in(
    program: &Path,
    args: &[&str],
    cwd: Option<&Path>,
    input: Option<&[u8]>,
    timeout: Duration,
) -> io::Result<Output> {
    let mut command = Command::new(program);
    command
        .args(args)
        .stdin(if input.is_some() { Stdio::piped() } else { Stdio::null() })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if let Some(cwd) = cwd {
        command.current_dir(cwd);
    }
    let mut child = command.spawn()?;
    if let (Some(input), Some(mut stdin)) = (input, child.stdin.take()) {
        let input = input.to_vec();
        thread::spawn(move || {
            use std::io::Write;
            let _ = stdin.write_all(&input);
        });
    }
    let pipes = [
        child.stdout.take().map(OwnedFd::from),
        child.stderr.take().map(OwnedFd::from),
    ];
    finish(child, pipes, timeout)
}

/// As [`run`], with its error output in `stdout` where it was written among the rest, as Python's
/// `subprocess.run(..., stdout=PIPE, stderr=STDOUT)` gives it; `stderr` is empty.
pub fn run_merged(program: &Path, args: &[&str], timeout: Duration) -> io::Result<Output> {
    let (output, input) = io::pipe()?;
    let child = Command::new(program)
        .args(args)
        .stdin(Stdio::null())
        .stdout(input.try_clone()?)
        .stderr(input)
        .spawn()?;
    // The command line, and with it this side's copies of the pipe's input, is gone, so the output ends when the
    // command's does.
    finish(child, [Some(output.into()), None], timeout)
}

/// Read the command's output and wait for it, killing it at its time limit. This thread does both, as starting one for
/// each would cost the printer more than the reading.
fn finish(mut child: Child, pipes: [Option<OwnedFd>; 2], timeout: Duration) -> io::Result<Output> {
    let deadline = Instant::now().checked_add(timeout);
    let left = || deadline.map(|deadline| deadline.saturating_duration_since(Instant::now()));
    let mut pipes = pipes.map(|pipe| pipe.map(std::fs::File::from));
    let mut output = [Vec::new(), Vec::new()];
    let mut ended: Option<ExitStatus> = None;
    let mut timed_out = false;
    while pipes.iter().any(Option::is_some) {
        // What it started may hold its output open after it ended, and is waited for without a limit.
        let wait = if ended.is_some() { None } else { left() };
        if wait.is_some_and(|wait| wait.is_zero()) {
            ended = child.try_wait()?;
            if ended.is_none() {
                child.kill()?;
                ended = Some(child.wait()?);
                timed_out = true;
            }
            continue;
        }
        let mut polled = [0, 1].map(|index| libc::pollfd {
            // A negative one is passed over.
            fd: pipes[index].as_ref().map_or(-1, AsRawFd::as_raw_fd),
            events: libc::POLLIN,
            revents: 0,
        });
        // Rounded up, so it doesn't end just short of the limit and spin.
        let milliseconds = wait.map_or(-1, |wait| i32::try_from(wait.as_millis() + 1).unwrap_or(i32::MAX));
        // SAFETY: `polled` is two entries for the call to fill in.
        if unsafe { libc::poll(polled.as_mut_ptr(), 2, milliseconds) } < 0 {
            let error = io::Error::last_os_error();
            if error.kind() == io::ErrorKind::Interrupted {
                continue;
            }
            let _ = child.kill();
            let _ = child.wait();
            return Err(error);
        }
        for (index, polled) in polled.iter().enumerate() {
            let Some(pipe) = pipes[index].as_mut().filter(|_| polled.revents != 0) else {
                continue;
            };
            let mut block = [0; 4096];
            match pipe.read(&mut block) {
                Ok(length) if length > 0 => output[index].extend_from_slice(&block[..length]),
                Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                _ => pipes[index] = None,
            }
        }
    }
    // A command's output ends just before it does, so it is looked for at once and then less and less often.
    let mut pause = Duration::from_micros(200);
    let status = loop {
        if let Some(status) = ended {
            break status;
        }
        ended = child.try_wait()?;
        if ended.is_none() {
            match left() {
                Some(left) if left.is_zero() => {
                    child.kill()?;
                    timed_out = true;
                    ended = Some(child.wait()?);
                }
                left => thread::sleep(pause.min(left.unwrap_or(pause))),
            }
            pause = (pause * 2).min(Duration::from_millis(50));
        }
    };
    let [stdout, stderr] = output.map(|bytes| match String::from_utf8(bytes) {
        Ok(text) => text,
        Err(error) => String::from_utf8_lossy(error.as_bytes()).into_owned(),
    });
    Ok(Output {
        status: if timed_out { None } else { status.code() },
        stdout,
        stderr,
        timed_out,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn output_and_status_come_back() {
        let output = run(
            Path::new("/bin/sh"),
            &["-c", "echo out; echo err >&2; exit 3"],
            Duration::from_secs(10),
        )
        .unwrap();
        assert_eq!(output.status, Some(3));
        assert_eq!(output.stdout, "out\n");
        assert_eq!(output.stderr, "err\n");
        assert!(!output.timed_out);
    }

    #[test]
    fn merged_output_keeps_its_order() {
        let output = run_merged(
            Path::new("/bin/sh"),
            &["-c", "echo out; echo err >&2; echo more; exit 1"],
            Duration::from_secs(10),
        )
        .unwrap();
        assert_eq!(output.status, Some(1));
        assert_eq!(output.stdout, "out\nerr\nmore\n");
        assert_eq!(output.stderr, "");
    }

    #[test]
    fn input_and_folder_are_given() {
        let output = run_in(
            Path::new("/bin/sh"),
            &["-c", "pwd; cat"],
            Some(Path::new("/")),
            Some(b"secret\n"),
            Duration::from_secs(10),
        )
        .unwrap();
        assert_eq!(output.stdout, "/\nsecret\n");
        let ignored = run_in(
            Path::new("/bin/sh"),
            &["-c", "exit 0"],
            None,
            Some(&[0u8; 1 << 20]),
            Duration::from_secs(10),
        );
        assert!(ignored.unwrap().success());
    }

    #[test]
    fn a_command_that_outlives_its_limit_is_killed() {
        let output = run(
            Path::new("/bin/sh"),
            &["-c", "exec sleep 30"],
            Duration::from_millis(200),
        )
        .unwrap();
        assert!(output.timed_out);
        assert!(!output.success());
    }

    #[test]
    fn a_command_that_closes_its_output_is_waited_for_and_killed_at_its_limit() {
        let run =
            |script: &str, limit| run(Path::new("/bin/sh"), &["-c", script], Duration::from_millis(limit)).unwrap();
        let output = run("echo out; exec >&- 2>&-; sleep 0.3; exit 4", 10_000);
        assert_eq!((output.status, output.stdout.as_str()), (Some(4), "out\n"));
        let started = Instant::now();
        let output = run("exec >&- 2>&- sleep 30", 200);
        assert!(output.timed_out && output.status.is_none());
        assert!(started.elapsed() < Duration::from_secs(10));
    }

    #[test]
    fn output_held_open_past_the_commands_end_is_read_to_its_end() {
        // The limit is the command's own, not that of what it left running.
        let output = run(
            Path::new("/bin/sh"),
            &["-c", "(sleep 0.6; echo late) & echo out; exit 2"],
            Duration::from_millis(300),
        )
        .unwrap();
        assert_eq!((output.status, output.stdout.as_str()), (Some(2), "out\nlate\n"));
        assert!(!output.timed_out);
    }

    #[test]
    fn more_output_than_the_pipes_hold_comes_back_from_both() {
        let output = run(
            Path::new("/bin/sh"),
            &[
                "-c",
                "head -c 300000 /dev/zero >&2; head -c 300000 /dev/zero; kill -9 $$",
            ],
            Duration::from_secs(10),
        )
        .unwrap();
        assert_eq!((output.stdout.len(), output.stderr.len()), (300_000, 300_000));
        assert_eq!((output.status, output.timed_out), (None, false));
    }

    #[test]
    fn a_missing_program_is_an_error() {
        assert!(run(Path::new("/nonexistent/program"), &[], Duration::from_secs(1)).is_err());
    }
}
