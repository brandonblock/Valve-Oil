//! HTTP and HTTPS to the add-ons' own servers: OctoEverywhere's service and a Spoolman.
//!
//! HTTPS goes through rustls with ring and trusts the certificates in the printer's own CA store, Debian's
//! `/etc/ssl/certs/ca-certificates.crt`, as Python's `urllib` trusted OpenSSL's default store there. The store is read
//! for each connection, so a change to it counts at once, and a printer without it trusts nothing.

use std::io::Read;
use std::net::SocketAddr;
use std::path::Path;
use std::sync::Arc;
use std::time::Duration;

use serde_json::Value;
use ureq::config::Config;
use ureq::http::Uri;
use ureq::tls::{parse_pem, Certificate, PemItem, RootCerts, TlsConfig, TlsProvider};
use ureq::unversioned::resolver::{ResolvedSocketAddrs, Resolver};
use ureq::unversioned::transport::{DefaultConnector, NextTimeout};
use ureq::Agent;
use vo_common::{net, paths};

const TRUST_STORE: &str = "/etc/ssl/certs/ca-certificates.crt";
const CERTIFICATES: &str = "/etc/ssl/certs";
/// The most of an answer read, as `response.read(4096)` read Spoolman's.
const ANSWER_LIMIT: u64 = 4096;

/// The certificates the printer trusts.
fn trusted() -> Vec<Certificate<'static>> {
    let bundle = paths::host(TRUST_STORE);
    let mut certificates = certificates_in(&bundle);
    if certificates.is_empty() {
        // A store without Debian's bundle, as OpenSSL's certificate folder.
        let mut files: Vec<_> = std::fs::read_dir(paths::host(CERTIFICATES))
            .map(|entries| entries.flatten().map(|entry| entry.path()).collect())
            .unwrap_or_default();
        files.retain(|path| {
            path.extension()
                .is_some_and(|extension| extension == "pem" || extension == "crt")
        });
        files.sort();
        for file in files {
            certificates.extend(certificates_in(&file));
        }
    }
    certificates
}

fn certificates_in(path: &Path) -> Vec<Certificate<'static>> {
    let Ok(pem) = std::fs::read(path) else {
        return Vec::new();
    };
    parse_pem(&pem)
        .filter_map(|item| match item {
            Ok(PemItem::Certificate(certificate)) => Some(certificate),
            _ => None,
        })
        .collect()
}

/// Answers a lookup with addresses already looked up, or through [`net::resolve`].
#[derive(Debug)]
struct Lookup(Option<Vec<SocketAddr>>);

impl Resolver for Lookup {
    fn resolve(&self, uri: &Uri, _config: &Config, _timeout: NextTimeout) -> Result<ResolvedSocketAddrs, ureq::Error> {
        let found = match &self.0 {
            Some(addresses) => addresses.clone(),
            None => {
                let host = uri
                    .host()
                    .ok_or(ureq::Error::HostNotFound)?
                    .trim_start_matches('[')
                    .trim_end_matches(']');
                let https = uri.scheme_str() == Some("https");
                let port = uri.port_u16().unwrap_or(if https { 443 } else { 80 });
                net::resolve(host, port).map_err(|_| ureq::Error::HostNotFound)?
            }
        };
        let mut addresses = self.empty();
        for address in found.into_iter().take(16) {
            addresses.push(address);
        }
        if addresses.is_empty() {
            return Err(ureq::Error::HostNotFound);
        }
        Ok(addresses)
    }
}

/// An agent whose every connection, read, and write has `timeout`, as a Python socket timeout has, and whose answers
/// are read whatever their status.
fn agent(lookup: Lookup, timeout: Duration, user_agent: Option<&str>, redirects: u32) -> Agent {
    // ring rather than aws-lc-rs, which rustls now prefers for its post-quantum key exchange: aws-lc is a large C
    // build that would add more than a megabyte to the program for two kinds of request to OctoEverywhere and a
    // Spoolman, where TLS 1.3 with X25519 is enough.
    #[allow(deprecated)]
    let provider = rustls::crypto::ring::default_provider();
    let tls = TlsConfig::builder()
        .provider(TlsProvider::Rustls)
        .root_certs(RootCerts::new_with_certs(&trusted()))
        .unversioned_rustls_crypto_provider(Arc::new(provider))
        .build();
    let config = Agent::config_builder()
        .tls_config(tls)
        .http_status_as_error(false)
        .max_redirects(redirects)
        .max_redirects_will_error(false)
        .user_agent(match user_agent {
            Some(name) => ureq::config::AutoHeaderValue::Provided(Arc::new(name.to_string())),
            None => ureq::config::AutoHeaderValue::None,
        })
        .timeout_connect(Some(timeout))
        .timeout_per_read(Some(timeout))
        .timeout_per_write(Some(timeout))
        .build();
    Agent::with_parts(config, DefaultConnector::new(), lookup)
}

/// Spoolman's info at `url` from one of `addresses`, if it answered 200 with JSON.
pub fn get_info(url: &str, addresses: Vec<SocketAddr>, timeout: Duration) -> Result<Value, String> {
    let mut response = agent(Lookup(Some(addresses)), timeout, None, 0)
        .get(url)
        .header("Accept", "application/json")
        .call()
        .map_err(|error| error.to_string())?;
    if response.status().as_u16() != 200 {
        return Err(format!("HTTP {}", response.status()));
    }
    let mut answer = Vec::new();
    response
        .body_mut()
        .as_reader()
        .take(ANSWER_LIMIT)
        .read_to_end(&mut answer)
        .map_err(|error| error.to_string())?;
    serde_json::from_slice(&answer).map_err(|error| error.to_string())
}

/// POST `body`, as `json.dumps` writes it, to `url` as `user_agent`, and read a 2xx answer as JSON.
pub fn post_json(url: &str, body: &Value, user_agent: &str, timeout: Duration) -> Result<Value, String> {
    let mut response = agent(Lookup(None), timeout, Some(user_agent), 10)
        .post(url)
        .header("Content-Type", "application/json")
        .send(vo_common::pyjson::dumps(body).as_bytes())
        .map_err(|error| error.to_string())?;
    let status = response.status().as_u16();
    if !(200..300).contains(&status) {
        return Err(format!("HTTP Error {status}"));
    }
    let answer = response.body_mut().read_to_vec().map_err(|error| error.to_string())?;
    serde_json::from_slice(&answer).map_err(|error| error.to_string())
}
