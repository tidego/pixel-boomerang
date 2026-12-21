//! Only modify a copy of the outgoing input, never the rollout or the baseline
//! used for WebSocket deltas. The default policy also covers the first send.
#[path = "stable_webp.rs"]
mod stable_webp;

use std::io::Cursor;
use std::num::NonZeroUsize;
use std::sync::LazyLock;

use base64::Engine;
use base64::engine::general_purpose::STANDARD;
use codex_protocol::models::ContentItem;
use codex_protocol::models::ContentItemKind;
use codex_protocol::models::ContentItemMetadata;
use codex_protocol::models::FunctionCallOutputBody;
use codex_protocol::models::FunctionCallOutputContentItem;
use codex_protocol::models::ImageReference;
use codex_protocol::models::ResponseItem;
use codex_utils_cache::BlockingLruCache;
use codex_utils_cache::sha1_digest;
use codex_utils_image::data_url_from_bytes;
use image::DynamicImage;
use image::ImageDecoder;
use image::ImageFormat;
use image::ImageReader;
use image::codecs::jpeg::JpegEncoder;
use image::imageops::FilterType;

const KIB: usize = 1024;
const MAX_SOURCE_BYTES: usize = 32 * 1024 * KIB;
const MAX_PIXELS: u64 = 10_240_000;
const MIN_PREVIEW: usize = 10 * KIB;
const MAX_PREVIEW: usize = 224 * KIB;
type Key = ([u8; 20], usize, usize);
type Cache = BlockingLruCache<Key, Option<String>>;
// Never hold source bytes, file names or thread identities in this cache. Each
// cached result is at most MAX_PREVIEW bytes and exists only in this process.
static PREVIEWS: LazyLock<Cache> =
    LazyLock::new(|| Cache::new(NonZeroUsize::new(128).unwrap_or(NonZeroUsize::MIN)));

#[derive(Clone, Copy)]
pub(super) enum Policy {
    Stable,
    Legacy(usize),
}

pub(super) fn configured_policy() -> Option<Policy> {
    let kib = std::env::var("CODEX_HISTORY_IMAGE_KIB")
        .ok()?
        .parse::<usize>()
        .ok()?;
    if !(128..=32768).contains(&kib) {
        return None;
    }
    match std::env::var("CODEX_IMAGE_MODE").as_deref() {
        Ok("legacy") => Some(Policy::Legacy(kib * KIB)),
        Err(std::env::VarError::NotPresent) | Ok("webp") => Some(Policy::Stable),
        _ => None,
    }
}

// A model item after an image is evidence the image was already provided. The
// tail may contain an unseen message, steering or parallel tool results.
fn history_end(items: &[ResponseItem]) -> usize {
    items
        .iter()
        .rposition(|item| match item {
            ResponseItem::Message { role, .. } => role == "assistant",
            ResponseItem::FunctionCall { .. }
            | ResponseItem::CustomToolCall { .. }
            | ResponseItem::LocalShellCall { .. }
            | ResponseItem::Reasoning { .. }
            | ResponseItem::Compaction { .. } => true,
            _ => false,
        })
        .unwrap_or(0)
}

#[derive(Clone, Copy, Debug)]
struct Slot {
    item: usize,
    part: usize,
    bytes: usize,
    user: bool,
}

fn source(image: &ImageReference) -> Option<&str> {
    let ImageReference::Inline { image_url } = image else {
        return None;
    };
    let (prefix, _) = image_url.split_once(',')?;
    (image_url.len() <= MAX_SOURCE_BYTES
        && matches!(
            prefix,
            "data:image/png;base64"
                | "data:image/jpeg;base64"
                | "data:image/jpg;base64"
                | "data:image/webp;base64"
        ))
    .then_some(image_url.as_str())
}

// The same allowlist governs both directions. No file references, URLs,
// encrypted messages or non-user instructions participate in image lookup.
fn visit_sources<'a>(entry: &'a ResponseItem, mut visit: impl FnMut(usize, &'a str, bool)) {
    match entry {
        ResponseItem::Message {
            role,
            content,
            encrypted_content: None,
            ..
        } if role == "user" => {
            for (part, value) in content.iter().enumerate() {
                if let ContentItem::InputImage { image, .. } = value
                    && let Some(url) = source(image)
                {
                    visit(part, url, true);
                }
            }
        }
        ResponseItem::FunctionCallOutput { output, .. }
        | ResponseItem::CustomToolCallOutput { output, .. } => {
            if let FunctionCallOutputBody::ContentItems(parts) = &output.body {
                for (part, value) in parts.iter().enumerate() {
                    if let FunctionCallOutputContentItem::InputImage { image, .. } = value
                        && let Some(url) = source(image)
                    {
                        visit(part, url, false);
                    }
                }
            }
        }
        _ => {}
    }
}

fn inventory(items: &[ResponseItem]) -> Vec<Slot> {
    let mut slots = Vec::new();
    for (item, entry) in items.iter().enumerate() {
        visit_sources(entry, |part, url, user| {
            slots.push(Slot {
                item,
                part,
                bytes: url.len(),
                user,
            });
        });
    }
    slots
}

// Identifiers are content lookups, not filesystem paths or access credentials.
// The lookup only examines the invoking session's active image items. The
// thread-specific digest also makes a reference meaningless in another chat.
const HISTORY_PREFIX: &str = "codex-history://";
const TOKEN_HEX_LEN: usize = 20;

fn history_path(thread: &str, digest: &[u8; 20]) -> String {
    use std::fmt::Write;
    let mut key = thread.as_bytes().to_vec();
    key.push(0);
    key.extend_from_slice(digest);
    let mut path = String::from(HISTORY_PREFIX);
    for byte in &sha1_digest(&key)[..TOKEN_HEX_LEN / 2] {
        let _ = write!(path, "{byte:02x}");
    }
    path
}

pub(crate) fn history_original<'a>(
    thread: &str,
    path: &str,
    items: impl DoubleEndedIterator<Item = &'a ResponseItem>,
) -> Option<String> {
    let token = path.strip_prefix(HISTORY_PREFIX)?;
    if configured_policy().is_none()
        || thread.is_empty()
        || token.len() != TOKEN_HEX_LEN
        || !token
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
    {
        return None;
    }
    for item in items.rev() {
        let mut matched = None;
        visit_sources(item, |_, url, _| {
            if matched.is_none()
                && url.len() > MIN_PREVIEW
                && history_path(thread, &sha1_digest(url.as_bytes())) == path
            {
                matched = Some(url);
            }
        });
        if let Some(url) = matched {
            return Some(url.to_owned());
        }
    }
    None
}

// Insert backwards after the scan so offsets still refer to their original
// images. Keep Responses Lite's positional metadata aligned with the new text.
fn insert_notice(entry: &mut ResponseItem, part: usize, path: &str) {
    let text = format!(
        "[Codex compressed preview. Only if needed for fine details, use view_image with path=\"{path}\" for the original in this chat.]"
    );
    let meta = match entry {
        ResponseItem::Message {
            content,
            internal_chat_message_metadata_passthrough,
            ..
        } => {
            content.insert(part, ContentItem::InputText { text });
            internal_chat_message_metadata_passthrough
        }
        ResponseItem::FunctionCallOutput {
            output,
            internal_chat_message_metadata_passthrough,
            ..
        }
        | ResponseItem::CustomToolCallOutput {
            output,
            internal_chat_message_metadata_passthrough,
            ..
        } => {
            let FunctionCallOutputBody::ContentItems(parts) = &mut output.body else {
                return;
            };
            parts.insert(part, FunctionCallOutputContentItem::InputText { text });
            internal_chat_message_metadata_passthrough
        }
        _ => return,
    };
    if let Some(meta) = meta {
        if let Some(kinds) = &mut meta.content_item_kinds {
            if kinds.len() < part {
                kinds.resize_with(part, || ContentItemKind("unknown".to_owned()));
            }
            kinds.insert(part, ContentItemKind("images.history_preview".to_owned()));
        }
        if let Some(sources) = &mut meta.content_item_metadata {
            if sources.len() < part {
                sources.resize_with(part, ContentItemMetadata::default);
            }
            sources.insert(part, ContentItemMetadata::harness());
        }
    }
}

fn image_at(items: &mut [ResponseItem], slot: Slot) -> Option<&mut ImageReference> {
    match items.get_mut(slot.item)? {
        ResponseItem::Message { content, .. } => match content.get_mut(slot.part)? {
            ContentItem::InputImage { image, .. } => Some(image),
            _ => None,
        },
        ResponseItem::FunctionCallOutput { output, .. }
        | ResponseItem::CustomToolCallOutput { output, .. } => {
            let FunctionCallOutputBody::ContentItems(parts) = &mut output.body else {
                return None;
            };
            match parts.get_mut(slot.part)? {
                FunctionCallOutputContentItem::InputImage { image, .. } => Some(image),
                _ => None,
            }
        }
        _ => None,
    }
}

fn preview(url: &str, target: usize, digest: [u8; 20]) -> Option<String> {
    let key = (digest, url.len(), target);
    if let Some(cached) = PREVIEWS.get(&key) {
        return cached;
    }
    let result = std::panic::catch_unwind(|| encode(url, target))
        .ok()
        .flatten()
        .filter(|v| v.len() < url.len() && v.len() <= MAX_PREVIEW);
    PREVIEWS.with_mut(|cache| {
        cache.put(key, result.clone());
    });
    result
}

fn encode(url: &str, target: usize) -> Option<String> {
    let (_, b64) = url.split_once(',')?;
    let bytes = STANDARD.decode(b64).ok()?;
    let reader = ImageReader::new(Cursor::new(&bytes))
        .with_guessed_format()
        .ok()?;
    match reader.format()? {
        // Animated content must never be replaced by a still.
        ImageFormat::Png if !bytes.windows(4).any(|s| s == b"acTL") => {}
        ImageFormat::WebP if !bytes.windows(4).any(|s| s == b"ANIM") => {}
        ImageFormat::Jpeg => {}
        _ => return None,
    }
    let mut decoder = reader.into_decoder().ok()?;
    let (w, h) = decoder.dimensions();
    if w == 0 || h == 0 || u64::from(w) * u64::from(h) > MAX_PIXELS || w.max(h) > 16384 {
        return None;
    }
    let orientation = decoder.orientation().ok();
    let mut original = DynamicImage::from_decoder(decoder).ok()?;
    if let Some(orientation) = orientation {
        original.apply_orientation(orientation);
    }
    let alpha = original.color().has_alpha() && original.to_rgba8().pixels().any(|p| p[3] != 255);
    // Opaque screenshots and photos use JPEG. Preserve actual transparency in PNG.
    if !alpha {
        original = DynamicImage::ImageRgb8(original.into_rgb8());
    }
    let mut edge = original.width().max(original.height()).min(1440);
    let mut best = None;
    for pass in 0..4 {
        let small;
        let image = if original.width().max(original.height()) > edge {
            small = original.resize(edge, edge, FilterType::Triangle);
            &small
        } else {
            &original
        };
        let mut buffer = Vec::new();
        let mime = if alpha {
            image
                .write_to(&mut Cursor::new(&mut buffer), ImageFormat::Png)
                .ok()?;
            "image/png"
        } else {
            let quality = if pass == 0 {
                84
            } else if pass == 1 {
                78
            } else {
                72
            };
            JpegEncoder::new_with_quality(&mut buffer, quality)
                .encode_image(image)
                .ok()?;
            "image/jpeg"
        };
        let len = 23 + buffer.len().div_ceil(3) * 4;
        if len < url.len()
            && len <= MAX_PREVIEW
            && best.as_ref().is_none_or(|x: &String| len < x.len())
        {
            best = Some(data_url_from_bytes(mime, &buffer));
        }
        if len <= target || edge <= 256 {
            break;
        }
        let scale = (target as f64 / len as f64).sqrt().clamp(0.36, 0.92);
        edge = ((edge as f64 * scale) as u32).max(256);
    }
    best
}

// Allocate more room to the user's images and the latest observations. Small
// images stay byte-identical. The budget is soft: never discard a required image.
fn targets(slots: &[Slot], budget: usize) -> Vec<usize> {
    let weights: Vec<usize> = slots
        .iter()
        .enumerate()
        .map(|(i, slot)| {
            let recent = i + 2 >= slots.len();
            if recent {
                4
            } else if slot.user {
                2
            } else {
                1
            }
        })
        .collect();
    let mut low = 0usize;
    let mut high = MAX_PREVIEW;
    while high - low > KIB {
        let mid = (low + high) / 2;
        let cost: usize = slots
            .iter()
            .zip(&weights)
            .map(|(slot, weight)| {
                slot.bytes
                    .min((mid * weight).clamp(MIN_PREVIEW, MAX_PREVIEW))
            })
            .sum();
        if cost <= budget {
            low = mid;
        } else {
            high = mid;
        }
    }
    weights
        .iter()
        .map(|weight| ((low * weight / KIB) * KIB).clamp(MIN_PREVIEW, MAX_PREVIEW))
        .collect()
}

pub(super) async fn wire_copy(
    input: &[ResponseItem],
    context: &[ResponseItem],
    policy: Policy,
    transport: &'static str,
    thread: &str,
) -> Option<Vec<ResponseItem>> {
    if thread.is_empty() {
        return None;
    }
    let Policy::Legacy(budget) = policy else {
        return stable_webp::wire_copy(input, context, transport, thread).await;
    };
    let end = history_end(input);
    let slots = inventory(&input[..end]);
    let before = slots.iter().map(|s| s.bytes).sum::<usize>();
    if before <= budget {
        return None;
    }
    let mut copy = input.to_vec();
    let thread = thread.to_owned();
    tokio::task::spawn_blocking(move || {
        let started = std::time::Instant::now();
        let mut notices = Vec::new();
        let mut saved = 0usize;
        for (&slot, target) in slots.iter().zip(targets(&slots, budget)) {
            if slot.bytes <= target { continue; }
            let Some(image) = image_at(&mut copy, slot) else { continue };
            let Some(url) = source(image) else { continue };
            let digest = sha1_digest(url.as_bytes());
            let Some(smaller) = preview(url, target, digest) else { continue };
            // Keep the original if the note and metadata would outweigh the reduction.
            if smaller.len() + 384 >= slot.bytes { continue; }
            saved += slot.bytes - smaller.len();
            *image = ImageReference::Inline { image_url: smaller };
            notices.push((slot, history_path(&thread, &digest)));
        }
        let reduced = notices.len();
        for (slot, path) in notices.into_iter().rev() {
            insert_notice(&mut copy[slot.item], slot.part, &path);
        }
        tracing::info!(target: "codex_media_budget", transport, images = slots.len(), reduced, before,
            after = before - saved, elapsed_ms = started.elapsed().as_millis() as u64,
            "historical image bytes on wire copy");
        (saved != 0).then_some(copy)
    }).await.ok().flatten()
}
