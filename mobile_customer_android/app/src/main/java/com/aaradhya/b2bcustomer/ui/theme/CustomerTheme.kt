package com.aaradhya.b2bcustomer.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

enum class BrandThemeVariant(val label: String) {
    TEAL_GOLD("Teal & Gold"),
    MARG_BLUE("Marg Blue"),
    EMERALD("Emerald")
}

data class BrandColors(
    val primary: Color,
    val primaryDark: Color,
    val primaryLight: Color,
    val accent: Color,
    val accentLight: Color,
    val canvas: Color,
    val card: Color,
    val hairline: Color,
    val textPrimary: Color,
    val textMuted: Color,
    val ok: Color,
    val okBg: Color,
    val warn: Color,
    val warnBg: Color,
    val bad: Color,
    val badBg: Color,
    val isDark: Boolean
)

val LocalBrandColors = staticCompositionLocalOf {
    brandColorsFor(BrandThemeVariant.TEAL_GOLD, dark = false)
}

fun brandColorsFor(variant: BrandThemeVariant, dark: Boolean): BrandColors {
    val (p, pd, pl, a, al) = when (variant) {
        BrandThemeVariant.TEAL_GOLD -> listOf(
            Color(0xFF00524A),
            Color(0xFF003A34),
            if (dark) Color(0xFF0D332F) else Color(0xFFE6F2F0),
            Color(0xFFC8922A),
            if (dark) Color(0xFF3A2D12) else Color(0xFFFDF6E7)
        )
        BrandThemeVariant.MARG_BLUE -> listOf(
            Color(0xFF0F4C81),
            Color(0xFF0A3459),
            if (dark) Color(0xFF102A45) else Color(0xFFEBF3FA),
            Color(0xFFE67E22),
            if (dark) Color(0xFF3B2410) else Color(0xFFFDF2E9)
        )
        BrandThemeVariant.EMERALD -> listOf(
            Color(0xFF065F46),
            Color(0xFF064E3B),
            if (dark) Color(0xFF0B3529) else Color(0xFFECFDF5),
            Color(0xFFD97706),
            if (dark) Color(0xFF3B270B) else Color(0xFFFFFBEB)
        )
    }

    return BrandColors(
        primary = p,
        primaryDark = pd,
        primaryLight = pl,
        accent = a,
        accentLight = al,
        canvas = if (dark) Color(0xFF0B1120) else Color(0xFFF8FAFC),
        card = if (dark) Color(0xFF111827) else Color(0xFFFFFFFF),
        hairline = if (dark) Color(0xFF1F2937) else Color(0xFFE2E8F0),
        textPrimary = if (dark) Color(0xFFF8FAFC) else Color(0xFF0F172A),
        textMuted = if (dark) Color(0xFF94A3B8) else Color(0xFF64748B),
        ok = if (dark) Color(0xFF34D399) else Color(0xFF047857),
        okBg = if (dark) Color(0xFF064E3B) else Color(0xFFECFDF5),
        warn = if (dark) Color(0xFFFBBF24) else Color(0xFFB45309),
        warnBg = if (dark) Color(0xFF451A03) else Color(0xFFFEF3C7),
        bad = if (dark) Color(0xFFF87171) else Color(0xFFE11D48),
        badBg = if (dark) Color(0xFF4C0519) else Color(0xFFFFF1F2),
        isDark = dark
    )
}

private val AppTypography = Typography(
    headlineSmall = TextStyle(fontSize = 20.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-0.3).sp),
    titleMedium = TextStyle(fontSize = 15.sp, fontWeight = FontWeight.Bold, letterSpacing = (-0.1).sp),
    bodyMedium = TextStyle(fontSize = 13.sp, lineHeight = 18.sp),
    labelMedium = TextStyle(fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
)

@Composable
fun AaradhyaCustomerTheme(
    variant: BrandThemeVariant = BrandThemeVariant.TEAL_GOLD,
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit
) {
    val bc = brandColorsFor(variant, darkTheme)
    val scheme = if (darkTheme) {
        darkColorScheme(
            primary = bc.primary,
            onPrimary = Color.White,
            primaryContainer = bc.primaryLight,
            secondary = bc.accent,
            onSecondary = Color.White,
            background = bc.canvas,
            onBackground = bc.textPrimary,
            surface = bc.card,
            onSurface = bc.textPrimary,
            outline = bc.hairline,
            error = bc.bad
        )
    } else {
        lightColorScheme(
            primary = bc.primary,
            onPrimary = Color.White,
            primaryContainer = bc.primaryLight,
            secondary = bc.accent,
            onSecondary = Color.White,
            background = bc.canvas,
            onBackground = bc.textPrimary,
            surface = bc.card,
            onSurface = bc.textPrimary,
            outline = bc.hairline,
            error = bc.bad
        )
    }

    CompositionLocalProvider(LocalBrandColors provides bc) {
        MaterialTheme(
            colorScheme = scheme,
            typography = AppTypography,
            content = content
        )
    }
}
