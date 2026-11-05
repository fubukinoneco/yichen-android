package com.yichen.android

/** Same no-replace primitive as the derived original .yid/profile/device publisher. */
internal object MobileIdentityFilePublisher {
    init { System.loadLibrary("yichen_identity_bridge") }
    external fun publishNoReplace(source: ByteArray, target: ByteArray): Int
}
