#include <errno.h>
#include <jni.h>
#include <stddef.h>
#include <stdint.h>

extern int32_t yichen_identity_publish_file_no_replace(const uint8_t*, size_t, const uint8_t*, size_t);

int32_t yichen_android_jni_publish(JNIEnv* env, jobject receiver, jbyteArray source, jbyteArray target) {
    (void)receiver;
    if (env == NULL || source == NULL || target == NULL) return EINVAL;
    const jsize source_size = (*env)->GetArrayLength(env, source);
    const jsize target_size = (*env)->GetArrayLength(env, target);
    if ((*env)->ExceptionCheck(env) || source_size <= 0 || source_size >= 4096 || target_size <= 0 || target_size >= 4096) return EINVAL;
    uint8_t source_bytes[4096];
    uint8_t target_bytes[4096];
    (*env)->GetByteArrayRegion(env, source, 0, source_size, (jbyte*)source_bytes);
    if ((*env)->ExceptionCheck(env)) return EINVAL;
    (*env)->GetByteArrayRegion(env, target, 0, target_size, (jbyte*)target_bytes);
    if ((*env)->ExceptionCheck(env)) return EINVAL;
    return yichen_identity_publish_file_no_replace(source_bytes, (size_t)source_size, target_bytes, (size_t)target_size);
}
