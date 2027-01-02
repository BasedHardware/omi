/*
 * Owns POSIX flock(2) JNI bindings for Android background batch journal locks.
 * Enforces open-file-description locking (not process-scoped fcntl locks) so
 * Kotlin and Dart FFI serialize safely even inside the same Android process.
 */
#include <errno.h>
#include <fcntl.h>
#include <jni.h>
#include <sys/file.h>
#include <unistd.h>

JNIEXPORT jint JNICALL
Java_com_friend_ios_batch_NativeBatchFileFlock_nativeLock(
    JNIEnv *env,
    jclass clazz,
    jstring jpath,
    jboolean blocking) {
  (void)clazz;
  if (jpath == NULL) {
    return -1;
  }
  const char *path = (*env)->GetStringUTFChars(env, jpath, NULL);
  if (path == NULL) {
    return -1;
  }
  int fd = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
  (*env)->ReleaseStringUTFChars(env, jpath, path);
  if (fd < 0) {
    return -1;
  }

  int op = LOCK_EX | (blocking == JNI_TRUE ? 0 : LOCK_NB);
  int rc;
  do {
    rc = flock(fd, op);
  } while (rc != 0 && errno == EINTR);

  if (rc != 0) {
    close(fd);
    return -1;
  }
  return (jint)fd;
}

JNIEXPORT void JNICALL
Java_com_friend_ios_batch_NativeBatchFileFlock_nativeUnlockAndClose(
    JNIEnv *env,
    jclass clazz,
    jint fd) {
  (void)env;
  (void)clazz;
  if (fd < 0) {
    return;
  }
  int rc;
  do {
    rc = flock((int)fd, LOCK_UN);
  } while (rc != 0 && errno == EINTR);
  close((int)fd);
}
