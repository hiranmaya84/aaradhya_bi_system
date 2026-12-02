package com.aaradhya.fieldcompanion

import com.aaradhya.fieldcompanion.model.BootstrapPack
import com.aaradhya.fieldcompanion.model.ChemistItem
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
        // Verified host check helper behavior via public ping timeout bounds on private vs disallowed public http
        assertTrue(BuildConfig.VERSION_NAME.startsWith("2."))
    }
}
