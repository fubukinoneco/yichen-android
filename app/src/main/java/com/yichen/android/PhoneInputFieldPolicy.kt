package com.yichen.android

import android.text.InputType
import android.view.inputmethod.EditorInfo

/** Only editor metadata is inspected. No field value, surrounding text or UI tree is read. */
internal object PhoneInputFieldPolicy {
    private val sensitive = Regex(
        "password|passcode|passwd|pass.?phrase|(?:^|[^a-z])pin(?:$|[^a-z])|(?:^|[^a-z])otp(?:$|[^a-z])|one.?time|verification.?code|security.?code|" +
            "credit.?card|card.?number|card.?no|cvv|cvc|secret|credential|api.?key|auth.?token|access.?token|" +
            "private.?key|seed.?phrase|recovery.?phrase|mnemonic|" +
            "bank.?account|identity.?number|social.?security|(?:^|[^a-z])ssn(?:$|[^a-z])|" +
            "密码|口令|验证码|校验码|动态码|密钥|私钥|令牌|助记词|恢复短语|银行卡|信用卡|卡号|安全码|身份证|证件号|支付密码",
        RegexOption.IGNORE_CASE,
    )

    internal fun sensitiveLabel(value: CharSequence?): Boolean = value != null &&
        (value.length > 512 || sensitive.containsMatchIn(value.toString().replace(Regex("([a-z])([A-Z])"), "$1 $2")))

    fun denial(editor: EditorInfo): String? {
        val kind = editor.inputType and InputType.TYPE_MASK_CLASS
        val variation = editor.inputType and InputType.TYPE_MASK_VARIATION
        if (kind !in setOf(InputType.TYPE_CLASS_TEXT, InputType.TYPE_CLASS_NUMBER,
                InputType.TYPE_CLASS_PHONE, InputType.TYPE_CLASS_DATETIME)) return "input_field_unsupported"
        if (kind == InputType.TYPE_CLASS_TEXT && variation in setOf(InputType.TYPE_TEXT_VARIATION_PASSWORD,
                InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD, InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD) ||
            kind == InputType.TYPE_CLASS_NUMBER && variation == InputType.TYPE_NUMBER_VARIATION_PASSWORD ||
            editor.imeOptions and EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING != 0) return "input_field_sensitive"
        if (editor.packageName.isNullOrBlank()) return "input_field_unsupported"
        val labels = listOf(editor.fieldName, editor.hintText, editor.label, editor.privateImeOptions)
        if (labels.any { it != null && it.length > 512 }) return "input_field_unsupported"
        if (labels.any(::sensitiveLabel)) return "input_field_sensitive"
        return null
    }
}
