//! The check every Valve Oil service makes before a POST changes anything.
//!
//! A POST must carry `X-Valve-Oil: <service>`. A web page from another origin can't add that header without a CORS
//! preflight, which the services never approve, so it can't make a browser on a trusted address change a setting or
//! start a job. A browser's `Origin` must also be the address the request was sent to, and the body a JSON object.

use serde_json::{Map, Value};

use crate::Request;

/// A request refused, with the status and message the service answers `{"error": message}` with.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HttpError {
    pub status: u16,
    pub message: String,
}

impl HttpError {
    pub fn new(status: u16, message: impl Into<String>) -> HttpError {
        HttpError {
            status,
            message: message.into(),
        }
    }
}

/// How one service checks a POST.
#[derive(Clone, Copy, Debug)]
pub struct ActionCheck {
    /// The `X-Valve-Oil` header's value, such as `status` or `addons`.
    pub service: &'static str,
    /// The largest body accepted.
    pub max_body: usize,
    /// Whether a `Transfer-Encoding` header is refused, as vo-status refuses it.
    pub refuse_transfer_encoding: bool,
    /// The status for a `Content-Length` that isn't a number: 400, or 500 where the Python service failed on it.
    pub bad_length_status: u16,
}

pub const HEADER: &str = "X-Valve-Oil";

impl ActionCheck {
    /// The POST's JSON object, or the error to answer with.
    pub fn check(&self, request: &mut Request) -> Result<Map<String, Value>, HttpError> {
        let headers = Headers {
            action: request.header(HEADER),
            content_type: request.header("Content-Type"),
            origin: request.header("Origin"),
            host: request.header("Host"),
            transfer_encoding: request.header("Transfer-Encoding"),
            content_length: request.header("Content-Length"),
        };
        let length = self.check_headers(&headers)?;
        let body = if length > 0 {
            request
                .body(length)
                .map_err(|_| HttpError::new(400, "Expected a JSON request."))?
        } else {
            Vec::new()
        };
        self.parse(&body)
    }

    fn check_headers(&self, headers: &Headers) -> Result<usize, HttpError> {
        if headers.action != Some(self.service) {
            return Err(HttpError::new(403, format!("Missing {HEADER} header.")));
        }
        if !headers.content_type.unwrap_or("").starts_with("application/json") {
            return Err(HttpError::new(400, "Expected a JSON request."));
        }
        if let Some(origin) = headers.origin.filter(|origin| !origin.is_empty()) {
            let sent_to = origin.split_once("://").map_or(origin, |(_, rest)| rest);
            if headers.host.is_none_or(|host| host.is_empty() || sent_to != host) {
                return Err(HttpError::new(403, "Cross-origin requests are not allowed."));
            }
        }
        if self.refuse_transfer_encoding && headers.transfer_encoding.is_some_and(|value| !value.is_empty()) {
            return Err(HttpError::new(400, "Expected a JSON request."));
        }
        let length = match headers.content_length.filter(|value| !value.is_empty()) {
            None => 0,
            Some(value) => {
                python_int(value).ok_or_else(|| HttpError::new(self.bad_length_status, "Expected a JSON request."))?
            }
        };
        if length < 0 || length as u128 > self.max_body as u128 {
            return Err(HttpError::new(400, "Request too large."));
        }
        Ok(length as usize)
    }

    fn parse(&self, body: &[u8]) -> Result<Map<String, Value>, HttpError> {
        if body.is_empty() {
            return Ok(Map::new());
        }
        match serde_json::from_slice::<Value>(body) {
            Ok(Value::Object(map)) => Ok(map),
            Ok(_) => Err(HttpError::new(400, "Expected a JSON object.")),
            Err(_) => Err(HttpError::new(400, "Expected a JSON request.")),
        }
    }
}

struct Headers<'a> {
    action: Option<&'a str>,
    content_type: Option<&'a str>,
    origin: Option<&'a str>,
    host: Option<&'a str>,
    transfer_encoding: Option<&'a str>,
    content_length: Option<&'a str>,
}

/// A number as Python's `int()` reads a header: surrounding spaces, a sign, and `_` between digits allowed.
fn python_int(text: &str) -> Option<i128> {
    let text = text.trim();
    let (negative, digits) = match text.as_bytes().first()? {
        b'-' => (true, &text[1..]),
        b'+' => (false, &text[1..]),
        _ => (false, text),
    };
    if digits.is_empty() || digits.starts_with('_') || digits.ends_with('_') || digits.contains("__") {
        return None;
    }
    let cleaned: String = digits.chars().filter(|character| *character != '_').collect();
    if !cleaned.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    let value: i128 = cleaned.parse().ok()?;
    Some(if negative { -value } else { value })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::tests::{exchange, start};
    use crate::Reply;
    use serde_json::json;

    const STATUS: ActionCheck = ActionCheck {
        service: "status",
        max_body: 1024,
        refuse_transfer_encoding: true,
        bad_length_status: 400,
    };

    fn post(headers: &str, body: &str) -> String {
        let port = start(|request| match STATUS.check(request) {
            Ok(body) => Reply::json(200, &Value::Object(body)),
            Err(error) => error.into(),
        });
        exchange(
            port,
            &format!("POST /api/x HTTP/1.0\r\nHost: printer.local\r\n{headers}\r\n{body}"),
        )
    }

    fn answer(text: &str) -> (u16, String) {
        let status = text[9..12].parse().unwrap();
        (status, text.split_once("\r\n\r\n").unwrap().1.to_string())
    }

    #[test]
    fn a_post_needs_the_services_header() {
        let (status, body) = answer(&post("Content-Type: application/json\r\nContent-Length: 2\r\n", "{}"));
        assert_eq!(
            (status, body.as_str()),
            (403, r#"{"error": "Missing X-Valve-Oil header."}"#)
        );
        let (status, _) = answer(&post("X-Valve-Oil: addons\r\nContent-Type: application/json\r\n", ""));
        assert_eq!(status, 403);
    }

    #[test]
    fn a_post_from_another_origin_is_refused() {
        let headers = "X-Valve-Oil: status\r\nContent-Type: application/json\r\nOrigin: http://evil.example\r\n";
        assert_eq!(
            answer(&post(headers, "")),
            (403, r#"{"error": "Cross-origin requests are not allowed."}"#.into())
        );
        let headers = "X-Valve-Oil: status\r\nContent-Type: application/json\r\nOrigin: http://printer.local\r\n";
        assert_eq!(answer(&post(headers, "")).0, 200);
    }

    #[test]
    fn the_body_must_be_a_small_json_object() {
        let base = "X-Valve-Oil: status\r\nContent-Type: application/json; charset=utf-8\r\n";
        let ok = post(&format!("{base}Content-Length: 13\r\n"), r#"{"enabled":1}"#);
        assert_eq!(answer(&ok), (200, r#"{"enabled": 1}"#.into()));
        let list = post(&format!("{base}Content-Length: 2\r\n"), "[]");
        assert_eq!(answer(&list), (400, r#"{"error": "Expected a JSON object."}"#.into()));
        let broken = post(&format!("{base}Content-Length: 2\r\n"), "{]");
        assert_eq!(
            answer(&broken),
            (400, r#"{"error": "Expected a JSON request."}"#.into())
        );
        let large = post(&format!("{base}Content-Length: 1025\r\n"), "");
        assert_eq!(answer(&large), (400, r#"{"error": "Request too large."}"#.into()));
        let text = post("X-Valve-Oil: status\r\nContent-Type: text/plain\r\n", "");
        assert_eq!(answer(&text).0, 400);
    }

    #[test]
    fn header_checks_follow_pythons_order() {
        let check = ActionCheck {
            service: "addons",
            max_body: 4096,
            refuse_transfer_encoding: false,
            bad_length_status: 500,
        };
        let headers = |length| Headers {
            action: Some("addons"),
            content_type: Some("application/json"),
            origin: None,
            host: Some("printer"),
            transfer_encoding: Some("chunked"),
            content_length: length,
        };
        assert_eq!(check.check_headers(&headers(Some(" 12 "))), Ok(12));
        assert_eq!(check.check_headers(&headers(Some("1_0"))), Ok(10));
        assert_eq!(check.check_headers(&headers(Some("ten"))).unwrap_err().status, 500);
        assert_eq!(check.check_headers(&headers(None)), Ok(0));
        assert_eq!(check.parse(b"{}"), Ok(Map::new()));
        assert_eq!(check.parse(br#"{"a": 1}"#).unwrap()["a"], json!(1));
    }
}
