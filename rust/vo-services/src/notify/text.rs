//! A notification's words, in the VO screen's language. Phrases the VO screen already has come from its catalog, so
//! both word a pause alike.

use serde_json::Value;
use vo_screen::data::format::{display_name, duration};
use vo_screen::data::i18n::{text, Language};

use super::watch::{Event, What};

/// The longest reason of Klipper's put in a message.
const REASON_CHARS: usize = 200;

/// The kinds of event a destination picks, by the names Valve Oil UI and the destinations file use.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Attention,
    Finished,
    Failed,
    Started,
    Cancelled,
    Resumed,
}

impl Kind {
    pub const ALL: [Kind; 6] = [
        Kind::Attention,
        Kind::Finished,
        Kind::Failed,
        Kind::Started,
        Kind::Cancelled,
        Kind::Resumed,
    ];

    pub fn id(self) -> &'static str {
        match self {
            Kind::Attention => "attention",
            Kind::Finished => "finished",
            Kind::Failed => "failed",
            Kind::Started => "started",
            Kind::Cancelled => "cancelled",
            Kind::Resumed => "resumed",
        }
    }

    pub fn parse(id: &str) -> Option<Kind> {
        Kind::ALL.into_iter().find(|kind| kind.id() == id)
    }

    pub fn of(what: &What) -> Kind {
        match what {
            What::Started => Kind::Started,
            What::Attention { .. } => Kind::Attention,
            What::Resumed => Kind::Resumed,
            What::Finished => Kind::Finished,
            What::Cancelled => Kind::Cancelled,
            What::Interrupted | What::Slipped | What::Error { .. } | What::Stopped { .. } => Kind::Failed,
        }
    }

    /// Apprise's type, which picks the message's color or icon where a service shows one.
    pub fn apprise(self) -> &'static str {
        match self {
            Kind::Attention => "warning",
            Kind::Finished => "success",
            Kind::Failed => "failure",
            Kind::Started | Kind::Cancelled | Kind::Resumed => "info",
        }
    }
}

/// How the printer is named and which language it speaks, as the operator set them.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Voice {
    pub language: Language,
    /// Empty when the printer has no name.
    pub printer: String,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Text {
    pub title: String,
    pub body: String,
}

impl Voice {
    fn titled(&self, title: &str, body: String) -> Text {
        let title = if self.printer.is_empty() {
            title.to_string()
        } else {
            format!("{} · {title}", self.printer)
        };
        // Some services refuse a message without a body.
        let body = if body.is_empty() { title.clone() } else { body };
        Text { title, body }
    }

    /// `event` in words, with how long a finished print took when that is known.
    pub fn event(&self, event: &Event, took: Option<f64>) -> Text {
        let language = self.language;
        let file = if event.file.is_empty() {
            String::new()
        } else {
            display_name(&event.file)
        };
        let lines = |rest: &str| {
            let parts: Vec<&str> = [file.as_str(), rest]
                .into_iter()
                .filter(|part| !part.is_empty())
                .collect();
            parts.join("\n")
        };
        let (title, body) = match &event.what {
            What::Started => (say(language, STARTED), file.clone()),
            What::Resumed => (say(language, RESUMED), file.clone()),
            What::Finished => {
                let took = took.map(|seconds| duration(seconds, language)).unwrap_or_default();
                (say(language, FINISHED), lines(&took))
            }
            What::Cancelled => (say(language, CANCELLED), file.clone()),
            What::Interrupted => (say(language, FAILED), lines(say(language, INTERRUPTED))),
            What::Slipped => (say(language, FAILED), lines(text(language, "A motor slipped"))),
            What::Error { message } => (say(language, FAILED), lines(&reason(message))),
            What::Stopped { message } => (text(language, "Klipper stopped"), lines(&reason(message))),
            What::Attention { reason, .. } => {
                let (title, rest) = pause(language, reason);
                (title, lines(rest))
            }
        };
        self.titled(title, body)
    }

    pub fn test(&self) -> Text {
        self.titled(say(self.language, TEST), say(self.language, TEST_BODY).to_string())
    }
}

/// Why the print waits and what to do, as Home's pause card says it. A runout, a tangle, a tool with no slot, and the
/// start's spool question have a screen of their own there, so their words are from here.
fn pause(language: Language, reason: &str) -> (&str, &str) {
    match reason {
        "spool_choice" | "no_slot" => (say(language, SPOOL_CHOICE), say(language, SPOOL_CHOICE_BODY)),
        "tangled" => (say(language, TANGLED), say(language, TANGLED_BODY)),
        "box_runout" => (say(language, BOX_RUNOUT), say(language, BOX_RUNOUT_BODY)),
        "external_runout" => (
            text(language, "The external spool ran out"),
            text(
                language,
                "Its filament ran out at the toolhead. Load the external spool, then resume.",
            ),
        ),
        "reload_failed" => (
            text(language, "The Box couldn't reload"),
            text(
                language,
                "A Box slot ran out and the automatic reload didn't load another slot. Load a spool, then resume.",
            ),
        ),
        "box_step" => (text(language, "The QIDI Box stopped"), say(language, BOX_STEP_BODY)),
        "step_loss" => (
            text(language, "A motor slipped"),
            text(
                language,
                "The toolhead may be off position. Resume homes X and Y first.",
            ),
        ),
        "z_offset" => (
            text(language, "The Z offset couldn't be measured"),
            text(
                language,
                "The console says why. Resume prints with your saved Z offset, so check it first. To measure again, cancel and start over.",
            ),
        ),
        _ => (
            text(language, "The print paused itself"),
            text(
                language,
                "The print file or a macro paused it, as for a filament change. Resume when you're ready.",
            ),
        ),
    }
}

/// Klipper's reason: the first line of its message, which for QIDI's errors is JSON with the text in `msg`.
fn reason(message: &str) -> String {
    let parsed = serde_json::from_str::<Value>(message).ok();
    let said = parsed
        .as_ref()
        .and_then(|value| value.get("msg").or_else(|| value.get("message")))
        .and_then(Value::as_str)
        .unwrap_or(message);
    let line = said.lines().map(str::trim).find(|line| !line.is_empty()).unwrap_or("");
    line.chars().take(REASON_CHARS).collect()
}

/// English, Russian, Hungarian, Chinese, Japanese, French.
type Words = [&'static str; 6];

fn say(language: Language, words: Words) -> &'static str {
    match language {
        Language::English => words[0],
        Language::Russian => words[1],
        Language::Hungarian => words[2],
        Language::Chinese => words[3],
        Language::Japanese => words[4],
        Language::French => words[5],
    }
}

const STARTED: Words = [
    "Print started",
    "Печать началась",
    "A nyomtatás elindult",
    "打印已开始",
    "印刷を開始しました",
    "Impression commencée",
];
const RESUMED: Words = [
    "Print resumed",
    "Печать продолжается",
    "A nyomtatás folytatódik",
    "打印已继续",
    "印刷を再開しました",
    "Impression reprise",
];
const FINISHED: Words = [
    "Print finished",
    "Печать завершена",
    "A nyomtatás elkészült",
    "打印已完成",
    "印刷が完了しました",
    "Impression terminée",
];
const CANCELLED: Words = [
    "Print cancelled",
    "Печать отменена",
    "Nyomtatás megszakítva",
    "打印已取消",
    "印刷がキャンセルされました",
    "Impression annulée",
];
const FAILED: Words = [
    "Print failed",
    "Печать прервана из-за ошибки",
    "A nyomtatás hibával leállt",
    "打印失败",
    "印刷に失敗しました",
    "Échec de l’impression",
];
const INTERRUPTED: Words = [
    "The printer or Klipper restarted before it finished.",
    "Принтер или Klipper перезапустился до её завершения.",
    "A nyomtató vagy a Klipper újraindult, mielőtt elkészült volna.",
    "打印完成前，打印机或 Klipper 重新启动了。",
    "完了する前にプリンターまたは Klipper が再起動しました。",
    "L’imprimante ou Klipper a redémarré avant la fin.",
];
const SPOOL_CHOICE: Words = [
    "The print is waiting for a spool",
    "Печать ждёт выбора катушки",
    "A nyomtatás tekercsre vár",
    "打印正在等待选择料盘",
    "印刷がスプールの選択を待っています",
    "L’impression attend une bobine",
];
const SPOOL_CHOICE_BODY: Words = [
    "Choose which spool it prints from.",
    "Выберите катушку для печати.",
    "Válaszd ki, melyik tekercsről nyomtasson.",
    "请选择用哪个料盘打印。",
    "どのスプールで印刷するかを選んでください。",
    "Choisissez la bobine à utiliser.",
];
const TANGLED: Words = [
    "The spool is tangled",
    "Катушка запуталась",
    "Összegabalyodott a tekercs",
    "料盘缠料",
    "スプールが絡まっています",
    "La bobine est emmêlée",
];
const TANGLED_BODY: Words = [
    "Untangle it, or continue from another spool.",
    "Распутайте её или продолжите с другой катушки.",
    "Bogozd ki, vagy folytasd egy másik tekercsről.",
    "请解开缠料，或用其他料盘继续。",
    "絡まりをほどくか、別のスプールで続けてください。",
    "Démêlez-la ou continuez avec une autre bobine.",
];
const BOX_RUNOUT: Words = [
    "A Box slot ran out",
    "В слоте Box закончился филамент",
    "Kifogyott egy Box rekesz",
    "Box 料槽已用尽",
    "Box スロットのフィラメントが切れました",
    "Un emplacement de la Box est vide",
];
const BOX_RUNOUT_BODY: Words = [
    "Load a spool, or continue from another one.",
    "Загрузите катушку или продолжите с другой.",
    "Tölts be egy tekercset, vagy folytasd egy másikról.",
    "请装入料盘，或用其他料盘继续。",
    "スプールを装填するか、別のスプールで続けてください。",
    "Chargez une bobine ou continuez avec une autre.",
];
const BOX_STEP_BODY: Words = [
    "Fix it on the Box card, then resume.",
    "Устраните проблему на карточке Box и продолжите печать.",
    "Javítsd a Box kártyán, majd folytasd.",
    "请在 Box 卡上处理，然后继续。",
    "Box カードで対処してから再開してください。",
    "Corrigez-le depuis la carte de la Box, puis reprenez.",
];
const TEST: Words = [
    "Test notification",
    "Пробное уведомление",
    "Tesztértesítés",
    "测试通知",
    "テスト通知",
    "Notification de test",
];
const TEST_BODY: Words = [
    "Notifications from this printer arrive here.",
    "Уведомления от этого принтера приходят сюда.",
    "A nyomtató értesítései ide érkeznek.",
    "此打印机的通知会发送到这里。",
    "このプリンターの通知はここに届きます。",
    "Les notifications de cette imprimante arrivent ici.",
];

#[cfg(test)]
mod tests {
    use super::*;

    const LANGUAGES: [Language; 6] = [
        Language::English,
        Language::Russian,
        Language::Hungarian,
        Language::Chinese,
        Language::Japanese,
        Language::French,
    ];

    fn event(what: What) -> Event {
        Event {
            what,
            file: "parts/cube.gcode".into(),
        }
    }

    #[test]
    fn a_message_names_the_printer_the_print_and_why() {
        let voice = Voice {
            language: Language::English,
            printer: "Garage Max".into(),
        };
        let finished = voice.event(&event(What::Finished), Some(4980.0));
        assert_eq!(finished.title, "Garage Max · Print finished");
        assert_eq!(finished.body, "cube\n1 h 23 m");
        let stopped = voice.event(
            &Event {
                what: What::Stopped {
                    message: "MCU 'mcu' shutdown: Timer too close\nThis often indicates the host is overloaded.".into(),
                },
                file: String::new(),
            },
            None,
        );
        assert_eq!(stopped.title, "Garage Max · Klipper stopped");
        assert_eq!(stopped.body, "MCU 'mcu' shutdown: Timer too close");
        let failed = Voice::default().event(
            &event(What::Error {
                message: r#"{"code":"key111", "msg":"Move out of range", "values":[]}"#.into(),
            }),
            None,
        );
        assert_eq!(failed.title, "Print failed");
        assert_eq!(failed.body, "cube\nMove out of range");
    }

    #[test]
    fn every_pause_reason_is_worded_in_every_language() {
        // Each reason `_reason` in installer/klipper/extras/load_alert.py gives.
        let source = include_str!("../../../../installer/klipper/extras/load_alert.py");
        let reasons = [
            "spool_choice",
            "no_slot",
            "tangled",
            "box_runout",
            "external_runout",
            "reload_failed",
            "box_step",
            "step_loss",
            "z_offset",
            "paused_by_print",
        ];
        for reason in reasons {
            assert!(source.contains(&format!("\"{reason}\"")), "{reason}");
            let english = pause(Language::English, reason);
            for language in &LANGUAGES[1..] {
                let words = pause(*language, reason);
                assert_ne!(words.0, english.0, "{reason} {language:?}");
                assert_ne!(words.1, english.1, "{reason} {language:?}");
            }
        }
        for language in &LANGUAGES[1..] {
            for phrase in ["Klipper stopped", "A motor slipped"] {
                assert_ne!(text(*language, phrase), phrase, "{language:?}");
            }
        }
    }

    #[test]
    fn a_message_always_has_a_body() {
        for language in LANGUAGES {
            let voice = Voice {
                language,
                printer: String::new(),
            };
            let stopped = Event {
                what: What::Stopped { message: String::new() },
                file: String::new(),
            };
            assert!(!voice.event(&stopped, None).body.is_empty());
        }
    }
}
