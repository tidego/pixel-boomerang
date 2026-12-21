// Synchronous, bounded libwebp adapter. Neither buffer escapes this call.
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <webp/encode.h>

struct output {
    uint8_t *data;
    size_t used;
    size_t capacity;
};

static int append(const uint8_t *data, size_t length, const WebPPicture *picture) {
    struct output *out = picture->custom_ptr;
    if (length > out->capacity - out->used) return 0;
    if (length) memcpy(out->data + out->used, data, length);
    out->used += length;
    return 1;
}

size_t pixel_webp(const uint8_t *rgba, size_t length, uint32_t width, uint32_t height,
                  int lossless, uint8_t *dest, size_t capacity) {
    if (!rgba || !dest || !width || !height || width > WEBP_MAX_DIMENSION ||
        height > WEBP_MAX_DIMENSION || (size_t)width * height * 4 != length) return 0;
    WebPConfig config;
    WebPPicture picture;
    if (!WebPConfigInit(&config) || !WebPPictureInit(&picture)) return 0;
    config.lossless = lossless;
    config.quality = lossless ? 80.0f : 85.0f;
    config.method = 4;
    config.exact = 1;  // keep RGB values even under fully transparent pixels
    if (!WebPValidateConfig(&config)) return 0;
    struct output out = {dest, 0, capacity};
    picture.use_argb = 1;
    picture.width = (int)width;
    picture.height = (int)height;
    picture.writer = append;
    picture.custom_ptr = &out;
    int ok = WebPPictureImportRGBA(&picture, rgba, (int)width * 4) &&
             WebPEncode(&config, &picture);
    WebPPictureFree(&picture);
    return ok ? out.used : 0;
}
