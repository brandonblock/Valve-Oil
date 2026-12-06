//! Running a command to completion with a time limit, as Python's `subprocess.run(..., capture_output=True,
//! timeout=...)` does.

use std::io::{self, Read};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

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
    let stdout = reader(child.stdout.take());
    let stderr = reader(child.stderr.take());
    finish(child, stdout, stderr, timeout)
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
    let stdout = reader(Some(output));
    finish(child, stdout, reader(None::<io::Empty>), timeout)
}

fn finish(
    mut child: std::process::Child,
    stdout: thread::JoinHandle<String>,
    stderr: thread::JoinHandle<String>,
    timeout: Duration,
) -> io::Result<Output> {
    let pid = child.id() as libc::pid_t;
    let (sender, receiver) = mpsc::channel();
    let waiter = thread::spawn(move || {
        let _ = sender.send(child.wait());
    });
    let (status, timed_out) = match receiver.recv_timeout(timeout) {
        Ok(status) => (status?, false),
        Err(_) => {
            // SAFETY: the child is not reaped until the waiter thread's wait() returns, so the pid is still its own.
            unsafe { libc::kill(pid, libc::SIGKILL) };
            (receiver.recv().map_err(io::Error::other)??, true)
        }
    };
    let _ = waiter.join();
    Ok(Output {
        status: if timed_out { None } else { status.code() },
        stdout: stdout.join().unwrap_or_default(),
        stderr: stderr.join().unwrap_or_default(),
        timed_out,
    })
}

fn reader<R: Read + Send + 'static>(source: Option<R>) -> thread::JoinHandle<String> {
    thread::spawn(move || {
        let mut bytes = Vec::new();
        if let Some(mut source) = source {
            let _ = source.read_to_end(&mut bytes);
        }
        String::from_utf8_lossy(&bytes).into_owned()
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
    fn a_missing_program_is_an_error() {
        assert!(run(Path::new("/nonexistent/program"), &[], Duration::from_secs(1)).is_err());
    }
}
