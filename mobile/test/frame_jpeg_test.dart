import 'dart:typed_data';

import 'package:attendance_app/clock/frame_jpeg.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:image/image.dart' as img;

void main() {
  test('NV21 frame becomes an upright, half-size JPEG', () {
    const w = 64, h = 48;
    // Y plane: bright top half, dark bottom half. UV plane: neutral (grey).
    final bytes = Uint8List(w * h + w * h ~/ 2);
    for (var y = 0; y < h; y++) {
      for (var x = 0; x < w; x++) {
        bytes[y * w + x] = y < h ~/ 2 ? 220 : 30;
      }
    }
    bytes.fillRange(w * h, bytes.length, 128);

    final jpeg = RawFrame.raw(bytes, w, h, w, 270, false).toJpegSync();
    final decoded = img.decodeJpg(jpeg)!;
    // Rotated by 270: width/height swap; half resolution.
    expect(decoded.width, h ~/ 2);
    expect(decoded.height, w ~/ 2);
    // The bright half of the sensor image ends up on the left after a 270 rotation.
    final left = decoded.getPixel(1, decoded.height ~/ 2).r;
    final right = decoded.getPixel(decoded.width - 2, decoded.height ~/ 2).r;
    expect(left, greaterThan(180));
    expect(right, lessThan(60));
  });

  test('BGRA frame converts colours correctly', () {
    const w = 8, h = 8;
    final bytes = Uint8List(w * h * 4);
    for (var i = 0; i < w * h; i++) {
      bytes[i * 4] = 10; // B
      bytes[i * 4 + 1] = 20; // G
      bytes[i * 4 + 2] = 240; // R
      bytes[i * 4 + 3] = 255;
    }
    final decoded = img.decodeJpg(RawFrame.raw(bytes, w, h, w * 4, 0, true).toJpegSync())!;
    final p = decoded.getPixel(2, 2);
    expect(p.r, greaterThan(200));
    expect(p.b, lessThan(60));
  });
}
