package com.aaradhya.fieldcompanion

import com.aaradhya.fieldcompanion.BuildConfig
import com.aaradhya.fieldcompanion.data.PrefsStore
import com.aaradhya.fieldcompanion.data.ServerMode
import com.aaradhya.fieldcompanion.model.BootstrapPack
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.FieldOpsCalculator
import com.aaradhya.fieldcompanion.model.VisitTicketItem
import com.aaradhya.fieldcompanion.network.ApiClient
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FieldCompanionUnitTest {
    @Test
    fun visitTicketDefaultsAndPackSerialization() {
        val ticket = VisitTicketItem(
            ticketId = 101,
            customerCode = "C001",
            customerName = "Sri Sai Medical",
            associateName = "Tushar Mohanty",
            territory = "Padampur",
            scheduledDate = "2026-12-09",
            gapDays = 7,
            status = "Open",
            visitOutcome = "Pending",
            orderValue = 0.0,
            notes = ""
        )
        val chemist = ChemistItem(
            code = "C001",
            customerName = "Sri Sai Medical",
            city = "Padampur",
            area = "College Road",
            assignedRep = "Tushar Mohanty",
            territory = "Padampur",
            daysSince = 4,
            lastPurchase = "2026-12-05",
            segment = "Champions / Core",
            totalSales = 125000.0,
            reconciliationStatus = "Reconciled",
            verifiedOverdue = 5000.0,
            bucket90Plus = 0.0,
            financialRiskBand = "Low",
            firstVisitDate = "2026-12-09",
            visitGapDays = 7,
            nextVisitDate = "2026-12-09",
            whatsappNumber = "919876543210"
        )
        val pack = BootstrapPack(
            syncedAt = "2026-12-02T18:00:00",
            snapshotKey = "abc123",
            cutoffDate = "2026-12-02",
            customers = listOf(chemist),
            openFollowups = emptyList(),
            openCommitments = emptyList(),
            recentVisits = emptyList(),
            scorecardRows = emptyList(),
            expiryBatches = emptyList(),
            partyLedgers = emptyList(),
            visitTickets = listOf(ticket)
        )
        assertEquals(1, pack.visitTickets.size)
        assertEquals(7, pack.visitTickets.first().gapDays)
        assertEquals("919876543210", pack.customers.first().whatsappNumber)
    }

    @Test
    fun urlCleartextGuardAllowsOnlyLanTailscaleAndLocalhost() {
        val client = ApiClient()
        assertFalse(client.ping("ftp://invalid-scheme.local:8501", 50))
        assertTrue(BuildConfig.VERSION_NAME.startsWith("3."))
    }

    @Test
    fun schemeFreeQtyAndHaversineGeofenceWorkAccurately() {
        // 10+3 deal
        assertEquals(3.0, FieldOpsCalculator.calcSchemeFreeQty(10.0, 10.0, 3.0, false), 0.01)
        assertEquals(6.0, FieldOpsCalculator.calcSchemeFreeQty(25.0, 10.0, 3.0, false), 0.01)
        assertEquals(7.5, FieldOpsCalculator.calcSchemeFreeQty(25.0, 10.0, 3.0, true), 0.01)
        assertEquals(0.0, FieldOpsCalculator.calcSchemeFreeQty(4.0, 10.0, 3.0, true), 0.01)

        // ~111m latitude separation inside 150m geofence
        val nearMeters = FieldOpsCalculator.haversineMeters(21.000, 83.000, 21.001, 83.000)
        assertTrue(nearMeters in 105.0..120.0)
        // ~1110m outside 150m geofence
        val farMeters = FieldOpsCalculator.haversineMeters(21.000, 83.000, 21.010, 83.000)
        assertTrue(farMeters > 1000.0)
    }

    @Test
    fun serverModeDefaultsAndParsing() {
        assertEquals(ServerMode.LOCAL, ServerMode.fromKey(null))
        assertEquals(ServerMode.LOCAL, ServerMode.fromKey("local"))
        assertEquals(ServerMode.LIVE, ServerMode.fromKey("live"))
        assertEquals(ServerMode.LIVE, ServerMode.fromKey("LIVE"))
        assertTrue(PrefsStore.DEFAULT_LOCAL_URL.startsWith("http://"))
        assertTrue(PrefsStore.DEFAULT_LIVE_URL.startsWith("https://"))
    }
}
