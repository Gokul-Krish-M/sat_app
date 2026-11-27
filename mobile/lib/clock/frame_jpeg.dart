import 'package:camera/camera.dart';
import 'package:flutter/foundation.dart';
import 'package:image/image.dart' as img;

/// A copy of one camera-stream frame, kept as evidence of the liveness action
/// (eyes open/closed, neutral face). The server re-checks the action on these frames.
class RawFrame {
  RawFrame._(this.bytes, this.width, this.height, this.bytesPerRow, this.rotation, this.bgra);

  /// Copies the frame: the camera reuses its buffers after the stream callback.
  /// Returns null for formats we can't convert.
  static RawFrame? copy(CameraImage image, int rotation) {
    if (image.planes.length != 1) return null;
    final plane = image.planes.first;
    final bgra = image.format.group == ImageFormatGroup.bgra8888;
    if (!bgra && image.format.group != ImageFormatGroup.nv21) return null;
    return RawFrame._(Uint8List.fromList(plane.bytes), image.width, image.height,
        plane.bytesPerRow, rotation, bgra);
  }

  @visibleForTesting
  RawFrame.raw(this.bytes, this.width, this.height, this.bytesPerRow, this.rotation, this.bgra);

  final Uint8List bytes;
  final int width, height, bytesPerRow, rotation;
  final bool bgra;

  /// Same as [toJpeg] but on the calling thread (tests).
  @visibleForTesting
  Uint8List toJpegSync() => _encode(this);

  /// Upright JPEG at half resolution (plenty for face landmarks), off the UI thread.
  Future<Uint8List> toJpeg() => compute(_encode, this);
}

int _clamp(int v) => v < 0 ? 0 : (v > 255 ? 255 : v);

Uint8List _encode(RawFrame f) {
  final w = f.width ~/ 2, h = f.height ~/ 2;
  final out = img.Image(width: w, height: h);
  final b = f.bytes, stride = f.bytesPerRow;
  if (f.bgra) {
    for (var y = 0; y < h; y++) {
      final row = (y * 2) * stride;
      for (var x = 0; x < w; x++) {
        final i = row + x * 2 * 4;
        out.setPixelRgb(x, y, b[i + 2], b[i + 1], b[i]);
      }
    }
  } else {
    // NV21: full-size Y plane, then interleaved V/U at half resolution.
    final ySize = stride * f.height;
    for (var y = 0; y < h; y++) {
      final sy = y * 2;
      final yRow = sy * stride;
      final uvRow = ySize + (sy >> 1) * stride;
      for (var x = 0; x < w; x++) {
        final sx = x * 2;
        final c = b[yRow + sx] - 16;
        final uv = uvRow + (sx & ~1);
        final e = b[uv] - 128; // V
        final d = b[uv + 1] - 128; // U
        out.setPixelRgb(
          x,
          y,
          _clamp((298 * c + 409 * e + 128) >> 8),
          _clamp((298 * c - 100 * d - 208 * e + 128) >> 8),
          _clamp((298 * c + 516 * d + 128) >> 8),
        );
      }
    }
  }
  // Sensor orientation = clockwise rotation that makes the frame upright. The server
  // also tries other orientations, so a phone that reports it oddly still works.
  final upright = f.rotation % 360 == 0 ? out : img.copyRotate(out, angle: f.rotation);
  return img.encodeJpg(upright, quality: 90);
}
