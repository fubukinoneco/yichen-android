use std::env;
use std::path::PathBuf;
use std::process::Command;

fn main() {
    println!("cargo:rerun-if-changed=src/file_publication_jni.c");
    println!("cargo:rerun-if-changed=src/resume_jni.c");
    println!("cargo:rerun-if-env-changed=YICHEN_NDK_LLVM_BIN");
    let target = env::var("TARGET").expect("build target");
    if !target.ends_with("-linux-android") { return; }
    let bin = PathBuf::from(env::var_os("YICHEN_NDK_LLVM_BIN").expect("isolated NDK bin path required"));
    let compiler = bin.join(if cfg!(windows) { "clang.exe" } else { "clang" });
    for name in ["file_publication_jni", "resume_jni"] {
        let object = PathBuf::from(env::var_os("OUT_DIR").expect("isolated build output")).join(format!("{name}.o"));
        let status = Command::new(&compiler).args(["-c", "-std=c11", "-fPIC", "-fvisibility=hidden", "-Werror"])
            .arg(format!("--target={target}34")).arg(format!("src/{name}.c")).arg("-o").arg(&object)
            .status().expect("execute isolated NDK C compiler");
        assert!(status.success(), "JNI {name} compilation failed");
        println!("cargo:rustc-link-arg={}", object.display());
    }
}
