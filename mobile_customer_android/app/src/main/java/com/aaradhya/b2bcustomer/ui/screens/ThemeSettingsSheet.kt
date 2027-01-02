package com.aaradhya.b2bcustomer.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.aaradhya.b2bcustomer.model.CustomerProfile
import com.aaradhya.b2bcustomer.ui.theme.BrandThemeVariant
import com.aaradhya.b2bcustomer.ui.theme.LocalBrandColors

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ThemeSettingsSheet(
    customer: CustomerProfile,
    currentVariant: BrandThemeVariant,
    darkMode: Boolean,
    isDemoMode: Boolean,
    onSelectVariant: (BrandThemeVariant) -> Unit,
    onToggleDarkMode: (Boolean) -> Unit,
    onSignOut: () -> Unit,
    onDismiss: () -> Unit
) {
    val bc = LocalBrandColors.current
    val swatches = mapOf(
        BrandThemeVariant.TEAL_GOLD to (Color(0xFF00524A) to Color(0xFFC8922A)),
        BrandThemeVariant.MARG_BLUE to (Color(0xFF0F4C81) to Color(0xFFE67E22)),
        BrandThemeVariant.EMERALD to (Color(0xFF065F46) to Color(0xFFD97706))
    )

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        containerColor = bc.card
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 20.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            Column {
                Text(customer.customerName, fontSize = 16.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                Text(
                    "Code: ${customer.customerCode} • ${customer.area}" + if (isDemoMode) " (Demo Mode)" else "",
                    fontSize = 12.sp,
                    color = bc.textMuted
                )
            }

            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("LIVE BRAND THEME", fontSize = 10.sp, fontWeight = FontWeight.Bold, color = bc.textMuted)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    BrandThemeVariant.entries.forEach { variant ->
                        val active = variant == currentVariant
                        val (pColor, aColor) = swatches[variant]!!
                        Surface(
                            modifier = Modifier
                                .weight(1f)
                                .clickable { onSelectVariant(variant) },
                            shape = RoundedCornerShape(14.dp),
                            color = if (active) bc.primaryLight else bc.canvas,
                            border = BorderStroke(1.5.dp, if (active) bc.primary else bc.hairline)
                        ) {
                            Column(
                                modifier = Modifier.padding(vertical = 10.dp, horizontal = 6.dp),
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(6.dp)
                            ) {
                                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Box(modifier = Modifier.size(14.dp).clip(CircleShape).background(pColor))
                                    Box(modifier = Modifier.size(14.dp).clip(CircleShape).background(aColor))
                                }
                                Text(variant.label, fontSize = 10.sp, fontWeight = FontWeight.Bold, color = bc.textPrimary)
                            }
                        }
                    }
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column {
                    Text("Dark Mode", fontSize = 13.sp, fontWeight = FontWeight.Bold, color = bc.textPrimary)
                    Text("Switch between light and dark surface", fontSize = 11.sp, color = bc.textMuted)
                }
                Switch(checked = darkMode, onCheckedChange = onToggleDarkMode)
            }

            Button(
                onClick = onSignOut,
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(14.dp),
                colors = ButtonDefaults.buttonColors(containerColor = bc.bad)
            ) {
                Text("Sign Out", fontWeight = FontWeight.Bold, color = Color.White)
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}
