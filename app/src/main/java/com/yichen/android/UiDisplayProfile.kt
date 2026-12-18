package com.yichen.android

internal data class UiDisplayProfile(
    val percent: Int,
    private val fonts: Map<Int, Float>,
    private val spacings: Map<Int, Int>,
    val touchTarget: Int,
    val toolbarGlyph: Int,
    val toolbarPadding: Int,
    val modulePadding: Int,
    val homeGlyph: Int,
    val avatarGlyph: Int,
    val conversationGlyph: Int,
    val settingsGlyph: Int,
    val homeIconBox: Int,
    val conversationIconBox: Int,
    val avatarBox: Int,
    val settingsIconBox: Int,
    val headingIcon: Int,
    val chevron: Int,
    val emptyLogo: Int,
    val moduleTileMin: Int,
    val settingsRowMin: Int,
    val conversationRowMin: Int,
    val outerInset: Int,
    val corner: Int,
    val drawerProjectionHeight: Int,
    val settingsNavigation: SettingsNavigationTypography,
) {
    fun font(baseline: Int): Float = fonts.getValue(baseline)
    fun spacing(baseline: Int): Int = if (baseline == 0) 0 else spacings.getValue(baseline)

    fun drawerUsesSearchPresentation(hasQuery: Boolean, imeVisible: Boolean): Boolean = hasQuery || imeVisible

    companion object {
        const val DEFAULT_PERCENT = 100
        val supported = listOf(50, 75, 100, 125, 150)
        private val fontTable = mapOf(
            12 to listOf(10f, 10f, 10f, 12f, 15f), 13 to listOf(10f, 10f, 10f, 13f, 16f),
            14 to listOf(10f, 10f, 11f, 14f, 18f), 15 to listOf(10f, 11f, 11f, 15f, 19f),
            16 to listOf(10f, 11f, 12f, 16f, 20f), 17 to listOf(11f, 12f, 13f, 17f, 21f),
            18 to listOf(12f, 13f, 14f, 18f, 23f), 20 to listOf(13f, 14f, 15f, 20f, 25f),
        )
        private val spacingTable = mapOf(
            3 to listOf(2, 2, 2, 3, 4), 4 to listOf(2, 2, 3, 4, 5),
            5 to listOf(2, 3, 4, 5, 6), 6 to listOf(3, 4, 4, 6, 8),
            8 to listOf(4, 5, 6, 8, 10), 9 to listOf(4, 6, 7, 9, 11),
            10 to listOf(5, 6, 8, 10, 12), 11 to listOf(6, 7, 8, 11, 14),
            12 to listOf(6, 8, 9, 12, 15), 14 to listOf(7, 9, 10, 14, 18),
            16 to listOf(8, 10, 12, 16, 20), 18 to listOf(9, 11, 14, 18, 22),
            20 to listOf(10, 12, 15, 20, 24), 22 to listOf(11, 14, 16, 22, 28),
            24 to listOf(12, 15, 18, 24, 30), 28 to listOf(14, 18, 21, 28, 35),
            32 to listOf(16, 20, 24, 32, 40),
        )
        private val settingsNavigationTable = listOf(
            SettingsNavigationTypography(13f, 12f, 11f, 10f),
            SettingsNavigationTypography(14f, 13f, 12f, 10f),
            SettingsNavigationTypography(16f, 14f, 13f, 11f),
            SettingsNavigationTypography(20f, 18f, 16f, 13f),
            SettingsNavigationTypography(25f, 23f, 20f, 16f),
        )
        private val profiles = supported.mapIndexed { index, percent ->
            UiDisplayProfile(percent, fontTable.mapValues { it.value[index] }, spacingTable.mapValues { it.value[index] },
                touchTarget = listOf(48, 48, 48, 48, 56)[index],
                toolbarGlyph = listOf(16, 18, 20, 24, 28)[index],
                toolbarPadding = listOf(16, 15, 14, 12, 14)[index],
                modulePadding = listOf(8, 9, 10, 12, 14)[index],
                homeGlyph = listOf(16, 18, 20, 24, 28)[index],
                avatarGlyph = listOf(16, 18, 20, 24, 28)[index],
                conversationGlyph = listOf(12, 12, 12, 16, 20)[index],
                settingsGlyph = listOf(12, 14, 16, 20, 22)[index],
                homeIconBox = listOf(32, 36, 40, 52, 60)[index],
                conversationIconBox = listOf(28, 30, 32, 40, 48)[index],
                avatarBox = listOf(40, 42, 44, 56, 64)[index],
                settingsIconBox = listOf(24, 28, 32, 36, 40)[index],
                headingIcon = listOf(20, 20, 22, 28, 32)[index],
                chevron = listOf(14, 14, 16, 20, 24)[index],
                emptyLogo = listOf(32, 36, 40, 48, 56)[index],
                moduleTileMin = listOf(80, 88, 92, 116, 140)[index],
                settingsRowMin = listOf(52, 56, 60, 68, 76)[index],
                conversationRowMin = listOf(48, 52, 52, 64, 76)[index],
                outerInset = listOf(10, 12, 15, 20, 24)[index],
                corner = listOf(6, 6, 6, 8, 8)[index],
                drawerProjectionHeight = listOf(512, 512, 512, 536, 568)[index],
                settingsNavigation = settingsNavigationTable[index])
        }.associateBy { it.percent }

        fun resolve(percent: Int): UiDisplayProfile = profiles[percent] ?: profiles.getValue(DEFAULT_PERCENT)
    }
}

internal data class SettingsNavigationTypography(
    val pageTitleSp: Float,
    val sectionTitleSp: Float,
    val entrySp: Float,
    val summarySp: Float,
)
