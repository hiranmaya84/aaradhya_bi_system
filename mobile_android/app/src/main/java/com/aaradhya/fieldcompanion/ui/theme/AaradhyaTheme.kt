package com.aaradhya.fieldcompanion.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

object AaradhyaPalette {
    val Cobalt = Color(0xFF1D4ED8)
    val CobaltDark = Color(0xFF1E40AF)
    val CobaltSoft = Color(0xFFEFF6FF)
    val Teal = Color(0xFF0D9488)
    val TealSoft = Color(0xFFCCFBF1)

    val CanvasLight = Color(0xFFF7F9FC)
    val CardLight = Color(0xFFFFFFFF)
    val HairlineLight = Color(0xFFE2E8F0)
    val TextPrimaryLight = Color(0xFF0F172A)
    val TextMutedLight = Color(0xFF475569)

    val CanvasDark = Color(0xFF0B1120)
    val CardDark = Color(0xFF131C31)
    val HairlineDark = Color(0xFF1E293B)
    val TextPrimaryDark = Color(0xFFF8FAFC)
    val TextMutedDark = Color(0xFF94A3B8)

    val Ok = Color(0xFF15803D)
    val OkBg = Color(0xFFDCFCE7)
    val Warn = Color(0xFFB45309)
    val WarnBg = Color(0xFFFEF3C7)
    val Bad = Color(0xFFB91C1C)
    val BadBg = Color(0xFFFEE2E2)
}

private val LightScheme = lightColorScheme(
    primary = AaradhyaPalette.Cobalt,
    onPrimary = Color.White,
    primaryContainer = AaradhyaPalette.CobaltSoft,
    onPrimaryContainer = AaradhyaPalette.CobaltDark,
    secondary = AaradhyaPalette.Teal,
    onSecondary = Color.White,
    secondaryContainer = AaradhyaPalette.TealSoft,
    background = AaradhyaPalette.CanvasLight,
    onBackground = AaradhyaPalette.TextPrimaryLight,
    surface = AaradhyaPalette.CardLight,
    onSurface = AaradhyaPalette.TextPrimaryLight,
    surfaceVariant = Color(0xFFF1F5F9),
    onSurfaceVariant = AaradhyaPalette.TextMutedLight,
    outline = AaradhyaPalette.HairlineLight,
    error = AaradhyaPalette.Bad,
    errorContainer = AaradhyaPalette.BadBg
)

private val DarkScheme = darkColorScheme(
    primary = Color(0xFF60A5FA),
    onPrimary = Color(0xFF0A192F),
    primaryContainer = Color(0xFF1E3A5F),
    onPrimaryContainer = Color(0xFFDBEAFE),
    secondary = Color(0xFF2DD4BF),
    onSecondary = Color(0xFF042F2E),
    background = AaradhyaPalette.CanvasDark,
    onBackground = AaradhyaPalette.TextPrimaryDark,
    surface = AaradhyaPalette.CardDark,
    onSurface = AaradhyaPalette.TextPrimaryDark,
    surfaceVariant = Color(0xFF1E293B),
    onSurfaceVariant = AaradhyaPalette.TextMutedDark,
    outline = AaradhyaPalette.HairlineDark,
    error = Color(0xFFF87171),
    errorContainer = Color(0xFF450A0A)
)

private val AppTypography = Typography(
    headlineSmall = TextStyle(
        fontSize = 22.sp,
        fontWeight = FontWeight.Bold,
        letterSpacing = (-0.3).sp
    ),
    titleMedium = TextStyle(
        fontSize = 16.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = (-0.1).sp
    ),
    bodyMedium = TextStyle(
        fontSize = 14.sp,
        lineHeight = 20.sp
    ),
    labelMedium = TextStyle(
        fontSize = 12.sp,
        fontWeight = FontWeight.Medium,
        fontFeatureSettings = "tnum"
    )
)

@Composable
fun AaradhyaTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit
) {
    MaterialTheme(
        colorScheme = if (darkTheme) DarkScheme else LightScheme,
        typography = AppTypography,
        content = content
    )
}
