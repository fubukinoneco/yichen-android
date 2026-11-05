#include <jni.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

/* Only this exact final class is accepted; no function-pointer or plaintext Python port. */
typedef struct {
    JavaVM* vm;
    jobject object;
    jmethodID seal, open, check, revoke, clock, protection, result_code, result_secret;
} ResumeVault;

static JNIEnv* environment(ResumeVault* vault, int* detach) {
    JNIEnv* env = NULL;
    *detach = 0;
    if ((*vault->vm)->GetEnv(vault->vm, (void**)&env, JNI_VERSION_1_6) == JNI_OK) return env;
    if ((*vault->vm)->AttachCurrentThread(vault->vm, &env, NULL) != JNI_OK) return NULL;
    *detach = 1;
    return env;
}
static int finish(ResumeVault* vault, JNIEnv* env, int detach, int code) {
    if (env != NULL && (*env)->ExceptionCheck(env)) { (*env)->ExceptionClear(env); code = 3; }
    if (detach) (*vault->vm)->DetachCurrentThread(vault->vm);
    return code;
}
static void clear_array(JNIEnv* env, jbyteArray array) {
    if (array == NULL) return;
    if ((*env)->ExceptionCheck(env)) (*env)->ExceptionClear(env);
    jsize size = (*env)->GetArrayLength(env, array);
    jbyte zero[1024] = {0};
    for (jsize offset = 0; offset < size; offset += 1024) {
        jsize count = size - offset;
        if (count > 1024) count = 1024;
        (*env)->SetByteArrayRegion(env, array, offset, count, zero);
    }
}

void* yichen_mobile_resume_vault_new(void* environment_pointer, void* object_pointer) {
    JNIEnv* env = (JNIEnv*)environment_pointer;
    jobject object = (jobject)object_pointer;
    if (env == NULL || object == NULL) return NULL;
    jclass expected = (*env)->FindClass(env, "com/yichen/android/MobileIdentityResumeVault");
    jclass actual = (*env)->GetObjectClass(env, object);
    if (expected == NULL || actual == NULL || !(*env)->IsSameObject(env, expected, actual)) {
        if ((*env)->ExceptionCheck(env)) (*env)->ExceptionClear(env);
        if (expected != NULL) (*env)->DeleteLocalRef(env, expected);
        if (actual != NULL) (*env)->DeleteLocalRef(env, actual);
        return NULL;
    }
    ResumeVault* vault = (ResumeVault*)calloc(1, sizeof(ResumeVault));
    if (vault != NULL) {
        (*env)->GetJavaVM(env, &vault->vm);
        vault->object = (*env)->NewGlobalRef(env, object);
        vault->seal = (*env)->GetMethodID(env, actual, "storeRecovery", "(Ljava/lang/String;J[B)I");
        vault->open = (*env)->GetMethodID(env, actual, "loadRecovery", "()Lcom/yichen/android/MobileIdentitySecretResult;");
        vault->check = (*env)->GetMethodID(env, actual, "checkRecovery", "(Ljava/lang/String;)I");
        vault->revoke = (*env)->GetMethodID(env, actual, "revokeRecovery", "()I");
        vault->clock = (*env)->GetMethodID(env, actual, "clockSnapshot", "()[J");
        vault->protection = (*env)->GetMethodID(env, actual, "protectionInfo", "()Ljava/lang/String;");
        jclass result = (*env)->FindClass(env, "com/yichen/android/MobileIdentitySecretResult");
        if (result != NULL) {
            vault->result_code = (*env)->GetMethodID(env, result, "getCode", "()I");
            vault->result_secret = (*env)->GetMethodID(env, result, "getSecret", "()[B");
            (*env)->DeleteLocalRef(env, result);
        }
        if ((*env)->ExceptionCheck(env) || vault->vm == NULL || vault->object == NULL || vault->seal == NULL
            || vault->open == NULL || vault->check == NULL || vault->revoke == NULL || vault->clock == NULL || vault->protection == NULL
            || vault->result_code == NULL || vault->result_secret == NULL) {
            if ((*env)->ExceptionCheck(env)) (*env)->ExceptionClear(env);
            if (vault->object != NULL) (*env)->DeleteGlobalRef(env, vault->object);
            free(vault);
            vault = NULL;
        }
    }
    (*env)->DeleteLocalRef(env, actual);
    (*env)->DeleteLocalRef(env, expected);
    return vault;
}

void yichen_mobile_resume_vault_drop(void* pointer) {
    ResumeVault* vault = (ResumeVault*)pointer;
    if (vault == NULL) return;
    int detach;
    JNIEnv* env = environment(vault, &detach);
    if (env != NULL) {
        (*env)->DeleteGlobalRef(env, vault->object);
        finish(vault, env, detach, 0);
    }
    memset(vault, 0, sizeof(*vault));
    free(vault);
}

int32_t yichen_mobile_resume_vault_seal(void* pointer, const uint8_t* id, size_t id_size,
    uint64_t expiry, const uint8_t* material, size_t material_size) {
    ResumeVault* vault = (ResumeVault*)pointer;
    if (vault == NULL || id == NULL || id_size != 32 || expiry > INT64_MAX || material == NULL || material_size == 0 || material_size > 8192) return 4;
    int detach;
    JNIEnv* env = environment(vault, &detach);
    if (env == NULL) return 3;
    char name[33];
    memcpy(name, id, 32); name[32] = 0;
    jstring reference = (*env)->NewStringUTF(env, name);
    jbyteArray bytes = (*env)->NewByteArray(env, (jsize)material_size);
    int code = 3;
    if (reference != NULL && bytes != NULL && !(*env)->ExceptionCheck(env)) {
        (*env)->SetByteArrayRegion(env, bytes, 0, (jsize)material_size, (const jbyte*)material);
        if (!(*env)->ExceptionCheck(env)) code = (*env)->CallIntMethod(env, vault->object, vault->seal, reference, (jlong)expiry, bytes);
    }
    if ((*env)->ExceptionCheck(env)) code = 3;
    clear_array(env, bytes);
    if (bytes != NULL) (*env)->DeleteLocalRef(env, bytes);
    if (reference != NULL) (*env)->DeleteLocalRef(env, reference);
    return finish(vault, env, detach, code);
}

int32_t yichen_mobile_resume_vault_open(void* pointer, uint8_t* output, size_t capacity, size_t* written) {
    ResumeVault* vault = (ResumeVault*)pointer;
    if (vault == NULL || output == NULL || written == NULL || capacity > 8192) return 4;
    *written = 0;
    int detach;
    JNIEnv* env = environment(vault, &detach);
    if (env == NULL) return 3;
    jobject result = (*env)->CallObjectMethod(env, vault->object, vault->open);
    jbyteArray bytes = NULL;
    int code = 3;
    if (result != NULL && !(*env)->ExceptionCheck(env)) {
        code = (*env)->CallIntMethod(env, result, vault->result_code);
        if (code == 0 && !(*env)->ExceptionCheck(env)) {
            bytes = (*env)->CallObjectMethod(env, result, vault->result_secret);
            if (bytes != NULL && !(*env)->ExceptionCheck(env)) {
                jsize size = (*env)->GetArrayLength(env, bytes);
                if (size > 0 && (size_t)size <= capacity) {
                    (*env)->GetByteArrayRegion(env, bytes, 0, size, (jbyte*)output);
                    if (!(*env)->ExceptionCheck(env)) *written = (size_t)size;
                } else code = 4;
            } else code = 4;
        }
    }
    if ((*env)->ExceptionCheck(env)) { code = 3; *written = 0; }
    clear_array(env, bytes);
    if (bytes != NULL) (*env)->DeleteLocalRef(env, bytes);
    if (result != NULL) (*env)->DeleteLocalRef(env, result);
    return finish(vault, env, detach, code);
}

int32_t yichen_mobile_resume_vault_revoke(void* pointer) {
    ResumeVault* vault = (ResumeVault*)pointer;
    if (vault == NULL) return 3;
    int detach;
    JNIEnv* env = environment(vault, &detach);
    if (env == NULL) return 3;
    int code = (*env)->CallIntMethod(env, vault->object, vault->revoke);
    return finish(vault, env, detach, code);
}

int32_t yichen_mobile_resume_vault_check(void* pointer, const uint8_t* id, size_t id_size) {
    ResumeVault* vault = (ResumeVault*)pointer;
    if (vault == NULL || id == NULL || id_size != 32) return 4;
    int detach;
    JNIEnv* env = environment(vault, &detach);
    if (env == NULL) return 3;
    char name[33];
    memcpy(name, id, 32); name[32] = 0;
    jstring reference = (*env)->NewStringUTF(env, name);
    int code = 3;
    if (reference != NULL && !(*env)->ExceptionCheck(env)) {
        code = (*env)->CallIntMethod(env, vault->object, vault->check, reference);
    }
    if (reference != NULL) (*env)->DeleteLocalRef(env, reference);
    return finish(vault, env, detach, code);
}

int32_t yichen_mobile_resume_vault_clock(void* pointer, uint64_t* output) {
    ResumeVault* vault = (ResumeVault*)pointer;
    if (vault == NULL || output == NULL) return 3;
    int detach;
    JNIEnv* env = environment(vault, &detach);
    if (env == NULL) return 3;
    jlongArray values = (*env)->CallObjectMethod(env, vault->object, vault->clock);
    int code = 3;
    if (values != NULL && !(*env)->ExceptionCheck(env) && (*env)->GetArrayLength(env, values) == 3) {
        jlong stamp[3];
        (*env)->GetLongArrayRegion(env, values, 0, 3, stamp);
        if (!(*env)->ExceptionCheck(env) && stamp[0] >= 0 && stamp[1] > 0 && stamp[2] >= 0) {
            for (size_t i = 0; i < 3; ++i) output[i] = (uint64_t)stamp[i];
            code = 0;
        }
    }
    if (values != NULL) (*env)->DeleteLocalRef(env, values);
    return finish(vault, env, detach, code);
}

int32_t yichen_mobile_resume_vault_info(void* pointer, uint8_t* output, size_t capacity, size_t* written) {
    ResumeVault* vault = (ResumeVault*)pointer;
    if (vault == NULL || output == NULL || written == NULL || capacity > 2048) return 3;
    *written = 0;
    int detach;
    JNIEnv* env = environment(vault, &detach);
    if (env == NULL) return 3;
    jstring value = (*env)->CallObjectMethod(env, vault->object, vault->protection);
    int code = 3;
    if (value != NULL && !(*env)->ExceptionCheck(env)) {
        const char* bytes = (*env)->GetStringUTFChars(env, value, NULL);
        if (bytes != NULL) {
            size_t size = strlen(bytes);
            if (size <= capacity) { memcpy(output, bytes, size); *written = size; code = 0; }
            (*env)->ReleaseStringUTFChars(env, value, bytes);
        }
    }
    if (value != NULL) (*env)->DeleteLocalRef(env, value);
    return finish(vault, env, detach, code);
}
