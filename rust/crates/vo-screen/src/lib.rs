//! The VO screen, Valve Oil's touchscreen app.
//!
//! # How a screen is built
//!
//! A screen is a function from the app's state to a frame. It lays out [`gfx::geom::Rect`]s in CSS pixels on the
//! upright 800x480 screen (the mockups' units), and records into a [`ui::frame::Ui`] the drawing steps
//! ([`ui::step::Step`]) and touch targets of VO UI's components ([`ui::widgets`]: cards, buttons, pills, section
//! labels, bars, spools, sparklines, confirm dialogs). Text is Montserrat at CSS sizes and weights
//! ([`gfx::text::TextStyle`]); [`ui::widgets::text`] places a line in a CSS line box. Colors come from
//! [`gfx::color::Theme`], VO UI's dark theme with the printer's accent.
//!
//! Screens never draw pixels themselves. [`ui::frame::Renderer`] compares each frame's steps with the last frame's
//! ([`ui::damage`]) and redraws only the areas that changed, so a screen can rebuild its whole frame on every state
//! change and a frame where nothing changed costs only its recording.
//!
//! # Where things are
//!
//! - [`gfx`]: colors and theme, geometry, text, icons, pictures, the canvas.
//! - [`ui`]: frames, damage, VO UI's components.
//! - [`panel`]: the framebuffer and touchscreen.
//! - [`data`]: Moonraker, the status service, and the printer state the screens read.
//! - [`screens`]: the frame around every screen and the screens themselves.
//! - [`app`]: the event loop that ties them together.
//! - [`cli`]: `vo-services screen` and its `render` command; [`run`] runs it.

// Widgets take a box, content, colors, and an action; layouts are clearer with them spelled out than bundled.
#![allow(clippy::too_many_arguments, clippy::type_complexity)]

pub mod app;
pub mod cli;
pub mod data;
pub mod fixture;
pub mod gfx;
pub mod panel;
pub mod screens;
pub mod ui;

pub use cli::run;
