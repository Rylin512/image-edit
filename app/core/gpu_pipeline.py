"""GPU implementations of the heavy image operations.

The pipeline runs in an offscreen OpenGL 3.3 context: the source arrives as a
texture, a fragment shader does the pixel work, and the result is read back from
a framebuffer object. Nothing here touches the widget tree, so the same code
serves the interactive preview and the full-resolution commit.

Every operation mirrors the semantics of :mod:`app.core.image_ops` and
:mod:`app.core.filters`. The CPU implementations stay authoritative: this module
is only used when a context can be created, and any failure falls back.
"""

from __future__ import annotations

import logging

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtGui import (
    QGuiApplication,
    QImage,
    QOffscreenSurface,
    QOpenGLContext,
    QOpenGLFunctions,
    QSurfaceFormat,
    QVector2D,
    QVector4D,
)
from PySide6.QtOpenGL import (
    QOpenGLFramebufferObject,
    QOpenGLFramebufferObjectFormat,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLTexture,
)

from app.core import depth
from app.core.image_ops import MOSAIC_BLOCK, apply_alpha

logger = logging.getLogger(__name__)

GL_TRIANGLES = 0x0004
GL_RGBA = 0x1908
GL_UNSIGNED_SHORT = 0x1403
GL_RGBA16 = 0x805B
MAX_BLUR_RADIUS = 8
SOFTWARE_PLATFORMS = frozenset({"offscreen", "minimal", "vnc", "webgl"})

_VERTEX = """#version 330 core
out vec2 uv;
void main() {
    vec2 pos = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    uv = pos;
    gl_Position = vec4(pos * 2.0 - 1.0, 0.0, 1.0);
}
"""

_COMMON = """#version 330 core
in vec2 uv;
out vec4 fragColor;
uniform sampler2D src;

vec3 to_linear(vec3 c) {
    return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c));
}

vec3 to_srgb(vec3 c) {
    return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), c));
}

// Qt's grayscale conversion goes through linear light, so the software and GPU
// paths agree on what "grey" means for saturation and vibrance.
float grey_level(vec3 c) {
    return to_srgb(vec3(dot(to_linear(c), vec3(0.2126, 0.7152, 0.0722)))).r;
}

vec4 source_rgba() { return texture(src, vec2(uv.x, 1.0 - uv.y)); }
vec3 source_pixel() { return source_rgba().rgb; }
float source_alpha() { return source_rgba().a; }
"""

_COLOUR = _COMMON + """
uniform int do_bc;
uniform int do_sat;
uniform int do_vib;
uniform float brightness;
uniform float contrast;
uniform float saturation;
uniform float vibrance;

vec3 apply_saturation(vec3 c, float k) {
    float g = grey_level(c);
    return clamp(g + (c - g) * k, 0.0, 1.0);
}

void main() {
    vec3 c = source_pixel();
    if (do_bc == 1) {
        c = clamp((c - 0.5) * contrast + 0.5 + brightness, 0.0, 1.0);
    }
    if (do_sat == 1) {
        c = apply_saturation(c, saturation);
    }
    if (do_vib == 1) {
        float grey = grey_level(c);
        float chroma = grey_level(abs(c - vec3(grey)));
        float weight = clamp(1.0 - 2.0 * chroma, 0.0, 1.0);
        vec3 boosted = apply_saturation(c, 1.0 + vibrance);
        c = mix(c, boosted, weight);
    }
    fragColor = vec4(c, source_alpha());
}
"""

_GREY = _COMMON + """
void main() {
    float g = grey_level(source_pixel());
    fragColor = vec4(g, g, g, source_alpha());
}
"""

_INVERT = _COMMON + """
void main() {
    fragColor = vec4(1.0 - source_pixel(), source_alpha());
}
"""

_LUT = _COMMON + """
uniform sampler2D lut;

void main() {
    vec3 c = source_pixel();
    vec3 mapped = vec3(
        texture(lut, vec2(c.r, 0.5)).r,
        texture(lut, vec2(c.g, 0.5)).g,
        texture(lut, vec2(c.b, 0.5)).b
    );
    fragColor = vec4(mapped, source_alpha());
}
"""

_BLUR = _COMMON + """
uniform vec2 step;
uniform int radius;

void main() {
    vec2 origin = vec2(uv.x, 1.0 - uv.y);
    vec3 total = vec3(0.0);
    for (int i = -8; i <= 8; ++i) {
        if (abs(i) <= radius) {
            total += texture(src, origin + step * float(i)).rgb;
        }
    }
    fragColor = vec4(total / float(2 * radius + 1), source_alpha());
}
"""

_MEDIAN = _COMMON + """
uniform vec2 texel;

float median9(float values[9]) {
    for (int i = 1; i < 9; ++i) {
        float key = values[i];
        int j = i - 1;
        while (j >= 0 && values[j] > key) {
            values[j + 1] = values[j];
            --j;
        }
        values[j + 1] = key;
    }
    return values[4];
}

void main() {
    vec2 origin = vec2(uv.x, 1.0 - uv.y);
    float reds[9];
    float greens[9];
    float blues[9];
    int slot = 0;
    for (int dy = -1; dy <= 1; ++dy) {
        for (int dx = -1; dx <= 1; ++dx) {
            vec3 sample_rgb = texture(src, origin + vec2(float(dx), float(dy)) * texel).rgb;
            reds[slot] = sample_rgb.r;
            greens[slot] = sample_rgb.g;
            blues[slot] = sample_rgb.b;
            ++slot;
        }
    }
    fragColor = vec4(median9(reds), median9(greens), median9(blues), source_alpha());
}
"""

_PIXELATE = _COMMON + """
uniform vec2 area_min;  // top-left of the region, in source uv
uniform vec2 area_max;  // bottom-right of the region, in source uv
uniform vec2 block_uv;  // block size in uv units

void main() {
    vec2 source_uv = vec2(uv.x, 1.0 - uv.y);
    vec3 colour;
    if (source_uv.x >= area_min.x && source_uv.x <= area_max.x
        && source_uv.y >= area_min.y && source_uv.y <= area_max.y) {
        vec2 cell = area_min + floor((source_uv - area_min) / block_uv) * block_uv;
        vec3 total = vec3(0.0);
        for (int row = 0; row < 8; ++row) {
            for (int column = 0; column < 8; ++column) {
                vec2 tap = cell + (vec2(float(column), float(row)) + 0.5) * block_uv / 8.0;
                total += texture(src, clamp(tap, area_min, area_max)).rgb;
            }
        }
        colour = total / 64.0;
    } else {
        colour = texture(src, source_uv).rgb;
    }
    fragColor = vec4(colour, source_alpha());
}
"""


class GpuPipeline:
    """Offscreen OpenGL renderer for the compute-heavy operations."""

    def __init__(
        self,
        surface: QOffscreenSurface,
        context: QOpenGLContext,
        functions: QOpenGLFunctions,
    ) -> None:
        self._surface = surface
        self._context = context
        self._functions = functions
        self._programs: dict[str, QOpenGLShaderProgram] = {}

    # -- lifecycle -------------------------------------------------------
    @classmethod
    def create(cls) -> GpuPipeline | None:
        """Build a pipeline, or None when the machine cannot host one."""
        if QGuiApplication.platformName() in SOFTWARE_PLATFORMS:
            return None
        try:
            surface = QOffscreenSurface()
            surface.setFormat(cls._format())
            surface.create()
            if not surface.isValid():
                return None

            context = QOpenGLContext()
            context.setFormat(cls._format())
            if not context.create():
                return None
            if not context.makeCurrent(surface):
                return None
            return cls(surface, context, QOpenGLFunctions(context))
        except Exception:  # pragma: no cover - driver specific
            logger.exception("Could not create the GPU pipeline")
            return None

    @staticmethod
    def _format() -> QSurfaceFormat:
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        # The compatibility profile keeps a default VAO, so a full-screen
        # triangle needs no vertex buffer of its own.
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CompatibilityProfile)
        return fmt

    # -- operations ------------------------------------------------------
    def adjust_colors(
        self,
        image: QImage,
        brightness: int = 0,
        contrast: int = 0,
        saturation: int = 0,
        vibrance: int = 0,
    ) -> QImage:
        if not any((brightness, contrast, saturation, vibrance)):
            return image.copy()
        uniforms = {
            "do_bc": 1 if (brightness or contrast) else 0,
            "brightness": brightness * 2.55 / 255.0,
            "contrast": max(0.0, 1.0 + contrast / 100.0),
            "do_sat": 1 if saturation else 0,
            "saturation": max(0.0, 1.0 + saturation / 100.0),
            "do_vib": 1 if vibrance else 0,
            "vibrance": vibrance / 100.0,
        }
        return self._render(_COLOUR, image, uniforms)

    def to_grayscale(self, image: QImage) -> QImage:
        return self._render(_GREY, image, {})

    def invert_colors(self, image: QImage) -> QImage:
        return self._render(_INVERT, image, {})

    def equalize(self, image: QImage) -> QImage:
        from app.core.image_ops import equalize_luts

        blue, green, red = equalize_luts(image)
        lut_image = QImage(256, 1, QImage.Format.Format_RGBA8888)
        for value in range(256):
            colour = lut_image.pixelColor(0, 0).fromRgb(red[value], green[value], blue[value])
            lut_image.setPixelColor(value, 0, colour)
        return self._render(_LUT, image, {}, lut=lut_image)

    def box_blur(self, image: QImage, radius: int = 1) -> QImage:
        if radius < 1:
            raise ValueError("denoise radius must be positive")
        radius = min(radius, MAX_BLUR_RADIUS)
        horizontal = self._render(
            _BLUR,
            image,
            {"radius": radius, "step": QVector2D(1.0 / image.width(), 0.0)},
        )
        return self._render(
            _BLUR,
            horizontal,
            {"radius": radius, "step": QVector2D(0.0, 1.0 / image.height())},
        )

    def gaussian_blur(self, image: QImage, radius: int = 1, passes: int = 3) -> QImage:
        result = image
        for _ in range(passes):
            result = self.box_blur(result, radius)
        return result

    def median_blur(self, image: QImage) -> QImage:
        return self._render(
            _MEDIAN,
            image,
            {"texel": QVector2D(1.0 / image.width(), 1.0 / image.height())},
        )

    def pixelate_region(self, image: QImage, rect: QRect, block: int = MOSAIC_BLOCK) -> QImage:
        """Mosaic one rectangle: average 4x4 taps per block, leave the rest alone."""
        target = rect.normalized().intersected(image.rect())
        if target.isEmpty():
            raise ValueError("mosaic area is outside the image")
        width, height = image.width(), image.height()
        columns = max(1, target.width() // block)
        rows = max(1, target.height() // block)
        area_min = QVector2D(target.x() / width, target.y() / height)
        area_max = QVector2D(
            (target.x() + target.width()) / width,
            (target.y() + target.height()) / height,
        )
        # Match the CPU grid exactly: it divides the region into whole blocks,
        # so the effective block size is region / block count.
        block_uv = QVector2D(
            target.width() / columns / width,
            target.height() / rows / height,
        )
        return self._render(
            _PIXELATE,
            image,
            {"area_min": area_min, "area_max": area_max, "block_uv": block_uv},
        )

    # -- rendering -------------------------------------------------------
    def _program(self, fragment: str) -> QOpenGLShaderProgram:
        program = self._programs.get(fragment)
        if program is not None:
            return program
        program = QOpenGLShaderProgram()
        if not program.addShaderFromSourceCode(QOpenGLShader.Vertex, _VERTEX):
            raise RuntimeError(f"vertex shader failed: {program.log()}")
        if not program.addShaderFromSourceCode(QOpenGLShader.Fragment, fragment):
            raise RuntimeError(f"fragment shader failed: {program.log()}")
        if not program.link():
            raise RuntimeError(f"shader link failed: {program.log()}")
        self._programs[fragment] = program
        return program

    def _render(
        self,
        fragment: str,
        image: QImage,
        uniforms: dict,
        *,
        lut: QImage | None = None,
    ) -> QImage:
        if image.isNull():
            raise ValueError("image operation needs a valid image")

        self._context.makeCurrent(self._surface)
        deep = depth.is_deep(image)
        width, height = image.width(), image.height()
        program = self._program(fragment)

        if deep:
            texture = self._texture16(image)
        else:
            texture = QOpenGLTexture(image.convertToFormat(QImage.Format.Format_RGBA8888))
            texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
            texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
            texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        lut_texture = None
        if lut is not None:
            lut_texture = QOpenGLTexture(lut)
            lut_texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
            lut_texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
            lut_texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)

        try:
            fbo = (
                self._framebuffer16(width, height)
                if deep
                else QOpenGLFramebufferObject(width, height)
            )
            if not fbo.isValid():
                raise RuntimeError("framebuffer object is invalid")
            fbo.bind()
            self._functions.glViewport(0, 0, width, height)

            program.bind()
            texture.bind(0)
            program.setUniformValue1i("src", 0)
            if lut_texture is not None:
                lut_texture.bind(1)
                program.setUniformValue1i("lut", 1)
            for name, value in uniforms.items():
                if isinstance(value, QVector4D):
                    program.setUniformValue(name, value)
                elif isinstance(value, QVector2D):
                    program.setUniformValue(name, value)
                elif isinstance(value, int):
                    program.setUniformValue1i(name, value)
                else:
                    program.setUniformValue1f(name, float(value))

            self._functions.glDrawArrays(GL_TRIANGLES, 0, 3)
            program.release()
            if deep:
                result = self._read16(fbo, width, height)
            else:
                result = fbo.toImage().convertToFormat(QImage.Format.Format_RGB32)
            fbo.release()
        finally:
            if lut_texture is not None:
                lut_texture.destroy()
            texture.destroy()

        if not deep and image.hasAlphaChannel():
            result = result.convertToFormat(QImage.Format.Format_ARGB32)
            apply_alpha(result, image)
        return result

    # -- 16-bit resources ------------------------------------------------
    @staticmethod
    def _texture16(image: QImage) -> QOpenGLTexture:
        channels = depth.channels16(image)
        texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
        texture.setFormat(QOpenGLTexture.TextureFormat.RGBA16_UNorm)
        texture.setSize(image.width(), image.height())
        texture.setMipLevels(1)
        texture.allocateStorage(
            QOpenGLTexture.PixelFormat.RGBA,
            QOpenGLTexture.PixelType.UInt16,
        )
        payloads = (
            channels.tobytes(),
            channels.data,
            int(channels.ctypes.data),
        )
        last_error: Exception | None = None
        for payload in payloads:
            try:
                texture.setData(
                    QOpenGLTexture.PixelFormat.RGBA,
                    QOpenGLTexture.PixelType.UInt16,
                    payload,
                )
                last_error = None
                break
            except TypeError as exc:
                last_error = exc
        if last_error is not None:
            raise RuntimeError("QOpenGLTexture rejected the 16-bit buffer") from last_error
        texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
        texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
        texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        return texture

    @staticmethod
    def _framebuffer16(width: int, height: int) -> QOpenGLFramebufferObject:
        frame_format = QOpenGLFramebufferObjectFormat()
        frame_format.setInternalTextureFormat(GL_RGBA16)
        return QOpenGLFramebufferObject(width, height, frame_format)

    def _read16(self, fbo: QOpenGLFramebufferObject, width: int, height: int) -> QImage:
        raw = np.empty((height, width, 4), dtype=np.uint16)
        last_error: Exception | None = None
        for target in (raw.data, raw, int(raw.ctypes.data)):
            try:
                self._functions.glReadPixels(
                    0,
                    0,
                    width,
                    height,
                    GL_RGBA,
                    GL_UNSIGNED_SHORT,
                    target,
                )
                last_error = None
                break
            except TypeError as exc:  # binding differences between PySide6 builds
                last_error = exc
        if last_error is not None:
            raise RuntimeError("glReadPixels rejected the 16-bit buffer") from last_error
        return depth.from_channels16(np.ascontiguousarray(np.flipud(raw)))
