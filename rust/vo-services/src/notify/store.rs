//! The destinations the operator set up, in a file only the printer's user reads, as an address holds the service's
//! token or password. It is outside the folders Moonraker serves, and no answer of this service has a whole address.

use std::io;
use std::path::PathBuf;
use std::sync::{Condvar, Mutex, MutexGuard};

use serde_json::{json, Value};
use vo_common::{files, jobs};

use super::log;
use super::text::Kind;

const LIMIT: u64 = 256 * 1024;

#[derive(Clone, Debug, PartialEq)]
pub struct Destination {
    pub id: u64,
    pub name: String,
    /// Apprise's address, with its secrets.
    pub url: String,
    /// The service's name, whether it takes a photo, and the address without its secrets, as Apprise gave them.
    pub service: String,
    pub takes_photo: bool,
    pub address: String,
    pub kinds: Vec<Kind>,
    pub photo: bool,
}

impl Destination {
    fn parse(value: &Value) -> Option<Destination> {
        let text = |key: &str| value.get(key)?.as_str().map(str::to_string);
        Some(Destination {
            id: value.get("id")?.as_u64()?,
            name: text("name")?,
            url: text("url")?,
            service: text("service")?,
            takes_photo: value.get("takes_photo")?.as_bool()?,
            address: text("address")?,
            kinds: kinds(value.get("events")?)?,
            photo: value.get("photo")?.as_bool()?,
        })
    }

    /// What Valve Oil UI gets, which is everything but the address's secrets.
    pub fn shown(&self) -> Value {
        let events: Vec<&str> = self.kinds.iter().map(|kind| kind.id()).collect();
        json!({"id": self.id, "name": self.name, "service": self.service, "takes_photo": self.takes_photo,
               "address": self.address, "events": events, "photo": self.photo})
    }

    fn saved(&self) -> Value {
        let mut value = self.shown();
        value["url"] = json!(self.url);
        value
    }
}

/// The kinds a list names, once each in their own order; None for one this service doesn't know.
pub fn kinds(value: &Value) -> Option<Vec<Kind>> {
    let named: Vec<Kind> = value
        .as_array()?
        .iter()
        .map(|id| id.as_str().and_then(Kind::parse))
        .collect::<Option<_>>()?;
    Some(Kind::ALL.into_iter().filter(|kind| named.contains(kind)).collect())
}

pub struct Store {
    path: PathBuf,
    destinations: Mutex<Vec<Destination>>,
    added: Condvar,
}

impl Store {
    /// The saved destinations. A file that can't be read is kept beside a new one.
    pub fn open(path: PathBuf) -> Store {
        let destinations = match jobs::read_json(&path, LIMIT) {
            Some(value) => value["destinations"]
                .as_array()
                .map(|all| all.iter().filter_map(Destination::parse).collect())
                .unwrap_or_default(),
            None => {
                if path.exists() {
                    log(&format!("{} can't be read and was set aside.", path.display()));
                    let _ = std::fs::rename(&path, path.with_extension("json.unreadable"));
                }
                Vec::new()
            }
        };
        Store {
            path,
            destinations: Mutex::new(destinations),
            added: Condvar::new(),
        }
    }

    fn lock(&self) -> MutexGuard<'_, Vec<Destination>> {
        self.destinations
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    pub fn all(&self) -> Vec<Destination> {
        self.lock().clone()
    }

    pub fn get(&self, id: u64) -> Option<Destination> {
        self.lock().iter().find(|destination| destination.id == id).cloned()
    }

    pub fn is_empty(&self) -> bool {
        self.lock().is_empty()
    }

    /// Wait until there is a destination.
    pub fn wait_for_any(&self) {
        let mut destinations = self.lock();
        while destinations.is_empty() {
            destinations = self
                .added
                .wait(destinations)
                .unwrap_or_else(|poisoned| poisoned.into_inner());
        }
    }

    /// Change the destinations and save them; one that couldn't be saved leaves them as they were.
    pub fn change<T>(&self, change: impl FnOnce(&mut Vec<Destination>) -> T) -> io::Result<T> {
        let mut destinations = self.lock();
        let mut next = destinations.clone();
        let answer = change(&mut next);
        let saved: Vec<Value> = next.iter().map(Destination::saved).collect();
        if let Some(folder) = self.path.parent() {
            std::fs::create_dir_all(folder)?;
        }
        files::replace(&self.path, json!({"destinations": saved}).to_string().as_bytes(), 0o600)?;
        *destinations = next;
        self.added.notify_all();
        Ok(answer)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn destination(id: u64) -> Destination {
        Destination {
            id,
            name: "Phone".into(),
            url: "ntfys://secret-topic".into(),
            service: "ntfy".into(),
            takes_photo: true,
            address: "ntfys://s...c".into(),
            kinds: vec![Kind::Attention, Kind::Finished],
            photo: false,
        }
    }

    #[test]
    fn destinations_come_back_from_a_file_only_the_user_reads() {
        let folder = std::env::temp_dir().join(format!("vo-notify-store-{}", std::process::id()));
        let path = folder.join("notifications.json");
        let store = Store::open(path.clone());
        assert!(store.is_empty());
        store.change(|all| all.push(destination(1))).unwrap();
        assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        assert_eq!(Store::open(path.clone()).all(), [destination(1)]);
        assert!(!destination(1).shown().to_string().contains("secret-topic"));

        std::fs::write(&path, "{").unwrap();
        assert!(Store::open(path.clone()).is_empty());
        assert!(folder.join("notifications.json.unreadable").exists());
        std::fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn kinds_are_known_and_named_once() {
        assert_eq!(
            kinds(&json!(["finished", "attention", "finished"])),
            Some(vec![Kind::Attention, Kind::Finished])
        );
        assert_eq!(kinds(&json!(["finished", "layer"])), None);
        assert_eq!(kinds(&json!("finished")), None);
    }
}
