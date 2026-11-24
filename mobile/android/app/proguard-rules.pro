# ML Kit face detection runs in a native library (libface_detector_v2_jni.so) that
# looks up Java classes and fields by name. If R8 renames or strips them, every
# detection call fails in release builds only and the camera never "sees" a face.
-keep class com.google.mlkit.** { *; }
-keep class com.google.android.gms.vision.** { *; }
-keep class com.google.android.gms.internal.mlkit_vision_face** { *; }
-keep class com.google.android.gms.internal.mlkit_vision_face_bundled** { *; }
-keep class com.google_mlkit_commons.** { *; }
-keep class com.google_mlkit_face_detection.** { *; }
-dontwarn com.google.mlkit.**
-dontwarn com.google.android.gms.**
