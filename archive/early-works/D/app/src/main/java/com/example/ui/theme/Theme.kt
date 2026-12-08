package com.example.ui.theme

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext

private val LinuxDarkColorScheme = darkColorScheme(
    primary = TechPrimaryCyan,
    onPrimary = Color.Black,
    primaryContainer = Color(0xFF004D40),
    onPrimaryContainer = TechPrimaryCyan,
    secondary = TechSecondaryGreen,
    onSecondary = Color.Black,
    background = TechDarkBackground,
    onBackground = TechOnBackground,
    surface = TechDarkSurface,
    onSurface = TechOnSurface,
    surfaceVariant = TechDarkSurfaceVariant,
    onSurfaceVariant = Color(0xFF8B949E)
)

@Composable
fun MyApplicationTheme(
    darkTheme: Boolean = true,
    dynamicColor: Boolean = false,
    content: @Composable () -> Unit
) {
    val colorScheme = LinuxDarkColorScheme

    MaterialTheme(
        colorScheme = colorScheme,
        typography = Typography,
        content = content
    )
}
