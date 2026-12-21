//! Per-image encoding. No recency, turn number, or other image affects the choice.
use std::collections::HashMap;
use std::io::Cursor;
use std::num::NonZeroUsize;
use std::sync::LazyLock;

use base64::Engine;
use base64::engine::general_purpose::STANDARD;
use codex_protocol::models::ImageReference;
use codex_protocol::models::ResponseItem;
use codex_utils_cache::BlockingLruCache;
use codex_utils_cache::sha1_digest;
use codex_utils_image::data_url_from_bytes;
use image::ColorType;
use image::DynamicImage;
use image::ImageDecoder;
use image::RgbaImage;
use image::codecs::jpeg::JpegDecoder;
use image::codecs::png::PngDecoder;
use image::codecs::webp::WebPDecoder;

use super::HISTORY_PREFIX;
use super::KIB;
use super::MAX_PIXELS;
use super::Slot;
use super::TOKEN_HEX_LEN;
use super::history_path;
use super::image_at;
use super::insert_notice;
use super::inventory;
use super::visit_sources;

const LOSSY_THRESHOLD: usize = 128 * KIB;
const MIN_SAVING: usize = 384;
const CACHE_BYTES: usize = 64 * 1024 * KIB;

#[link(name = "pixel_webp", kind = "static")]
unsafe extern "C" {
    fn pixel_webp(
        rgba: *const u8,
        length: usize,
        width: u32,
        height: u32,
        lossless: i32,
        dest: *mut u8,
        capacity: usize,
    ) -> usize;
}

fn decode(mut decoder: impl ImageDecoder) -> Option<RgbaImage> {
    let (w, h) = decoder.dimensions();
    if w == 0
        || h == 0
        || w.max(h) > 16383
        || u64::from(w) * u64::from(h) > MAX_PIXELS
        || !matches!(
            decoder.color_type(),
            ColorType::L8 | ColorType::La8 | ColorType::Rgb8 | ColorType::Rgba8
        )
    {
        return None;
    }
    let orientation = decoder.orientation().ok()?;
    let mut image = DynamicImage::from_decoder(decoder).ok()?;
    image.apply_orientation(orientation);
    Some(image.into_rgba8())
}

fn still(mime: &str, bytes: &[u8]) -> Option<RgbaImage> {
    let reader = Cursor::new(bytes);
    match mime {
        "data:image/png;base64" => {
            let decoder = PngDecoder::new(reader).ok()?;
            if decoder.is_apng().ok()? {
                return None;
            }
            decode(decoder)
        }
        "data:image/webp;base64" => {
            let decoder = WebPDecoder::new(reader).ok()?;
            if decoder.has_animation() {
                return None;
            }
            decode(decoder)
        }
        "data:image/jpeg;base64" | "data:image/jpg;base64" => {
            decode(JpegDecoder::new(reader).ok()?)
        }
        _ => None,
    }
}

fn candidate(image: &RgbaImage, lossless: bool, limit: usize) -> Option<String> {
    // Abort the writer if even the encoded bytes would exceed the URL cutoff.
    let capacity = (limit.checked_sub(MIN_SAVING + 1 + "data:image/webp;base64,".len())? / 4) * 3;
    let mut out = vec![0u8; capacity];
    // SAFETY: the C wrapper validates dimensions and lengths, checks every
    // write against capacity, and releases the picture before returning.
    // Both non-overlapping slices stay alive for this synchronous call.
    let len = unsafe {
        pixel_webp(
            image.as_ptr(),
            image.len(),
            image.width(),
            image.height(),
            i32::from(lossless),
            out.as_mut_ptr(),
            out.len(),
        )
    };
    if len == 0 || len > out.len() {
        return None;
    }
    let url = data_url_from_bytes("image/webp", &out[..len]);
    (url.len() + MIN_SAVING < limit).then_some(url)
}

#[derive(Clone)]
struct Encoded {
    url: String,
    lossy: bool,
}

fn encode(url: &str) -> Option<Encoded> {
    let (mime, b64) = url.split_once(',')?;
    let bytes = STANDARD.decode(b64).ok()?;
    let pixels = still(mime, &bytes)?;
    let lossless = candidate(&pixels, true, url.len());
    let limit = lossless.as_ref().map_or(url.len(), String::len);
    if limit > LOSSY_THRESHOLD
        && pixels.pixels().all(|p| p[3] == 255)
        && let Some(url) = candidate(&pixels, false, limit)
    {
        return Some(Encoded { url, lossy: true });
    }
    lossless.map(|url| Encoded { url, lossy: false })
}

// Cache negative results too. Retain neither original data nor session handles.
type Key = ([u8; 20], usize);
type Cache = BlockingLruCache<Key, Option<Encoded>>;
static CACHE: LazyLock<Cache> =
    LazyLock::new(|| Cache::new(NonZeroUsize::new(128).unwrap_or(NonZeroUsize::MIN)));

fn remember(key: Key, result: &Option<Encoded>) {
    CACHE.with_mut(|cache| {
        cache.put(key, result.clone());
        let mut size: usize = cache
            .iter()
            .filter_map(|(_, v)| v.as_ref())
            .map(|v| v.url.len())
            .sum();
        while size > CACHE_BYTES {
            let Some((_, value)) = cache.pop_lru() else {
                break;
            };
            if let Some(value) = value {
                size -= value.url.len();
            }
        }
    });
}

fn safe_encode(url: &str) -> Option<Encoded> {
    std::panic::catch_unwind(|| encode(url)).ok().flatten()
}

// Cold restarts can present a whole session at once. Only distinct cache
// misses use workers. Limit concurrency and commit results in input order.
fn batch(pending: &[(Key, &str)], results: &mut HashMap<Key, Option<Encoded>>) {
    for chunk in pending.chunks(3) {
        std::thread::scope(|scope| {
            let workers: Vec<_> = chunk
                .iter()
                .skip(1)
                .map(|&(_, url)| {
                    std::thread::Builder::new().spawn_scoped(scope, move || safe_encode(url))
                })
                .collect();
            let first = safe_encode(chunk[0].1);
            let rest =
                workers
                    .into_iter()
                    .zip(&chunk[1..])
                    .map(|(worker, &(_, url))| match worker {
                        Ok(handle) => handle.join().ok().flatten(),
                        Err(_) => safe_encode(url),
                    });
            for (&(key, _), result) in chunk.iter().zip(std::iter::once(first).chain(rest)) {
                remember(key, &result);
                results.insert(key, result);
            }
        });
    }
}

// A view_image lookup is an explicit request for the original. Pair the call
// and its output using the full context, even when the wire delta is only the
// output. A code-mode call can mix originals and new images in the same result.
fn lookups(context: &[ResponseItem]) -> HashMap<&str, Vec<String>> {
    let mut refs = HashMap::new();
    for item in context {
        match item {
            ResponseItem::FunctionCall {
                name,
                arguments,
                call_id,
                ..
            } if name == "view_image"
                && let Ok(args) = serde_json::from_str::<serde_json::Value>(arguments)
                && let Some(path) = args.get("path").and_then(|v| v.as_str())
                && path.starts_with(HISTORY_PREFIX) =>
            {
                refs.insert(call_id.as_str(), vec![path.to_owned()]);
            }
            ResponseItem::CustomToolCall {
                name,
                input,
                call_id,
                ..
            } if name == "exec" => {
                for (pos, _) in input.match_indices(HISTORY_PREFIX) {
                    if let Some(path) = input.get(pos..pos + HISTORY_PREFIX.len() + TOKEN_HEX_LEN) {
                        refs.entry(call_id.as_str())
                            .or_default()
                            .push(path.to_owned());
                    }
                }
            }
            _ => {}
        }
    }
    refs
}

pub(super) async fn wire_copy(
    input: &[ResponseItem],
    context: &[ResponseItem],
    transport: &'static str,
    thread: &str,
) -> Option<Vec<ResponseItem>> {
    let slots = inventory(input);
    if !slots.iter().any(|s| s.bytes > MIN_SAVING) {
        return None;
    }
    let refs = lookups(context);
    let recalled: HashMap<usize, Vec<String>> = input
        .iter()
        .enumerate()
        .filter_map(|(i, item)| {
            let id = match item {
                ResponseItem::FunctionCallOutput {
                    call_id: Some(id), ..
                }
                | ResponseItem::CustomToolCallOutput { call_id: id, .. } => id,
                _ => return None,
            };
            refs.get(id.as_str()).map(|paths| (i, paths.clone()))
        })
        .collect();
    let thread = thread.to_owned();
    let mut copy = input.to_vec();
    tokio::task::spawn_blocking(move || {
        let started = std::time::Instant::now();
        let mut results = HashMap::new();
        let mut pending = Vec::new();
        let mut selected = Vec::new();
        for (item, entry) in copy.iter().enumerate() {
            visit_sources(entry, |part, url, user| {
                if url.len() <= MIN_SAVING {
                    return;
                }
                let digest = sha1_digest(url.as_bytes());
                if let Some(paths) = recalled.get(&item)
                    && paths.contains(&history_path(&thread, &digest))
                {
                    return;
                }
                let key = (digest, url.len());
                results.entry(key).or_insert_with(|| {
                    CACHE.get(&key).unwrap_or_else(|| {
                        pending.push((key, url));
                        None
                    })
                });
                selected.push((
                    Slot {
                        item,
                        part,
                        user,
                        bytes: url.len(),
                    },
                    key,
                ));
            });
        }
        batch(&pending, &mut results);
        let mut notices = Vec::new();
        let mut saved = 0usize;
        let mut reduced = 0usize;
        for (slot, key) in selected {
            let Some(Some(encoded)) = results.get(&key) else {
                continue;
            };
            let Some(image) = image_at(&mut copy, slot) else {
                continue;
            };
            let digest = key.0;
            if encoded.lossy {
                notices.push((slot, history_path(&thread, &digest)));
            }
            reduced += 1;
            saved += slot.bytes - encoded.url.len();
            *image = ImageReference::Inline {
                image_url: encoded.url.clone(),
            };
        }
        let before = slots.iter().map(|s| s.bytes).sum::<usize>();
        tracing::info!(target: "codex_media_budget", transport, images = slots.len(), reduced,
            lossy = notices.len(), before, after = before - saved,
            elapsed_ms = started.elapsed().as_millis() as u64, "stable WebP on wire copy");
        for (slot, path) in notices.into_iter().rev() {
            insert_notice(&mut copy[slot.item], slot.part, &path);
        }
        (saved != 0).then_some(copy)
    })
    .await
    .ok()
    .flatten()
}
