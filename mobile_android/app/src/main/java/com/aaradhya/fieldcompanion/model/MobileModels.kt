package com.aaradhya.fieldcompanion.model

data class UserInfo(
    val userId: Int,
    val username: String,
    val displayName: String,
    val role: String,
    val impersonatedByUsername: String? = null,
    val impersonatedByDisplayName: String? = null
)

data class ImpersonatableUser(
    val username: String,
    val displayName: String,
    val role: String
)

data class CreditGuardInfo(
    val status: String = "OK",
    val utilizationPct: Double? = null,
    val creditLimit: Double? = null,
    val totalOutstanding: Double = 0.0,
    val d90Plus: Double = 0.0,
    val warningMessage: String = "",
    val blockOrders: Boolean = false
)

data class CatalogSkuItem(
    val productCode: String,
    val productName: String,
    val packing: String = "",
    val unit: String = "",
    val gcode: String = "",
    val ratePtr: Double = 0.0,
    val mrp: Double = 0.0,
    val dealQty: Double = 0.0,
    val freeQty: Double = 0.0,
    val halfScheme: Int = 0,
    val balanceQty: Double = 0.0,
    val nearExpiryFlag: String = "",
    val recommendedDiscountPct: Double = 0.0,
    val clearanceRule: String = ""
)

object FieldOpsCalculator {
    fun calcSchemeFreeQty(
        qty: Double,
        dealQty: Double,
        freeQty: Double,
        halfScheme: Boolean = false
    ): Double {
        if (qty <= 0.0 || dealQty <= 0.0 || freeQty <= 0.0) return 0.0
        val full = kotlin.math.floor(qty / dealQty) * freeQty
        val rem = qty % dealQty
        val half = if (halfScheme && rem >= (dealQty / 2.0)) (freeQty / 2.0) else 0.0
        return kotlin.math.round((full + half) * 100.0) / 100.0
    }

    fun haversineMeters(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
        val r = 6371000.0
        val p1 = Math.toRadians(lat1)
        val p2 = Math.toRadians(lat2)
        val dp = Math.toRadians(lat2 - lat1)
        val dl = Math.toRadians(lon2 - lon1)
        val a = kotlin.math.sin(dp / 2.0) * kotlin.math.sin(dp / 2.0) +
            kotlin.math.cos(p1) * kotlin.math.cos(p2) *
            kotlin.math.sin(dl / 2.0) * kotlin.math.sin(dl / 2.0)
        return 2.0 * r * kotlin.math.atan2(kotlin.math.sqrt(a), kotlin.math.sqrt(1.0 - a))
    }

    fun calcRewardStatus(totalSales: Double): Pair<Int, Double> {
        val sales = kotlin.math.max(0.0, totalSales)
        val lac = 100000.0
        val tier = kotlin.math.min(20, (sales / lac).toInt())
        val amtNext = if (tier < 20) kotlin.math.max(0.0, ((tier + 1) * lac) - sales) else 0.0
        return tier to amtNext
    }

    fun normalizeWhatsappPhone(raw: String, defaultCountry: String = "91"): String {
        val trimmed = raw.trim()
        if (trimmed.isEmpty() || trimmed.lowercase() in setOf("nan", "none", "null")) return ""
        val noDotZero = trimmed.replace(Regex("\\.0+$"), "")
        var digits = noDotZero.replace(Regex("\\D+"), "")
        if (digits.isEmpty()) return ""
        if (digits.length == 11 && digits.endsWith("0") && digits[0] in setOf('6', '7', '8', '9')) {
            digits = digits.dropLast(1)
        }
        return when {
            digits.length == 10 -> "$defaultCountry$digits"
            digits.length == 11 && digits.startsWith("0") -> "$defaultCountry${digits.drop(1)}"
            else -> digits
        }
    }
}

data class ChemistItem(
    val code: String,
    val customerName: String,
    val city: String,
    val area: String,
    val assignedRep: String,
    val territory: String,
    val daysSince: Int,
    val lastPurchase: String,
    val segment: String,
    val totalSales: Double,
    val reconciliationStatus: String,
    val verifiedOverdue: Double?,
    val bucket90Plus: Double?,
    val financialRiskBand: String,
    val assignmentStatus: String = "Pending",
    val assignmentNotes: String = "",
    val statusUpdatedAt: String = "",
    val statusUpdatedBy: String = "",
    val firstVisitDate: String = "",
    val visitGapDays: Int = 0,
    val nextVisitDate: String = "",
    val whatsappNumber: String = "",
    val topSkus: List<String> = emptyList(),
    val creditGuard: CreditGuardInfo = CreditGuardInfo(),
    val storeLat: Double? = null,
    val storeLng: Double? = null,
    val geofenceRadiusM: Int = 150,
    val rewardDeliveredTiers: List<Int> = emptyList()
)

data class ScheduledVisitItem(
    val visitId: Int,
    val visitDate: String,
    val representative: String,
    val customerCode: String,
    val customerName: String,
    val territory: String,
    val priority: String,
    val purpose: String,
    val status: String,
    val outcome: String,
    val orderValue: Double,
    val nextFollowup: String,
    val notes: String,
    val scheduleSource: String
)

data class MessageTemplateItem(
    val templateId: Int,
    val name: String,
    val campaignType: String,
    val targetSegment: String,
    val messageBody: String
)

data class VisitTicketItem(
    val ticketId: Int,
    val customerCode: String,
    val customerName: String,
    val associateName: String,
    val territory: String,
    val scheduledDate: String,
    val gapDays: Int,
    val status: String,
    val visitOutcome: String,
    val orderValue: Double,
    val notes: String,
    val visitId: Int? = null,
    val nextTicketId: Int? = null
)

data class AssignedActionItem(
    val actionId: Int,
    val customerCode: String,
    val customerName: String,
    val actionCategory: String,
    val suggestedAction: String,
    val priority: String,
    val status: String,
    val assignedTo: String,
    val dueDate: String,
    val notes: String
)

data class OpenBillItem(
    val vcn: String,
    val voucher: String,
    val invtype: String,
    val invoiceDate: String,
    val dueDate: String,
    val originalAmount: Double,
    val outstandingBalance: Double,
    val overdueDays: Int,
    val ageingBucket: String
)

data class LedgerAdjustmentItem(
    val voucher: String,
    val txDate: String,
    val bookCode: String,
    val classification: String,
    val signedAmount: Double,
    val unallocatedAmount: Double
)

data class LastTxnInfo(
    val date: String,
    val amount: Double,
    val billNo: String,
    val voucherNo: String,
    val days: Int?
)

data class PartyLedgerItem(
    val accountCode: String,
    val accountName: String,
    val accountGroup: String,
    val assignedRep: String,
    val territory: String,
    val reportingDate: String,
    val reconciliationStatus: String,
    val ledgerOpening: Double,
    val ledgerDebits: Double,
    val ledgerCredits: Double,
    val ledgerClosing: Double,
    val openBillOutstanding: Double,
    val unallocatedAdvances: Double,
    val unallocatedCredits: Double,
    val reconciliationDiff: Double,
    val verifiedOverdue: Double?,
    val financialRiskBand: String,
    val bucketNotDue: Double,
    val bucketCurrent: Double,
    val bucket1To30: Double,
    val bucket31To60: Double,
    val bucket61To90: Double,
    val bucket90Plus: Double,
    val openBills: List<OpenBillItem>,
    val adjustments: List<LedgerAdjustmentItem>,
    val lastPayment: LastTxnInfo? = null,
    val lastOrder: LastTxnInfo? = null,
    val totalOpenBills: Int = openBills.size
)

data class ExpiryBatchItem(
    val productCode: String,
    val productName: String,
    val batchNumber: String,
    val expiryDate: String,
    val daysToExpiry: Int?,
    val expiryBucket: String,
    val quantity: Double,
    val unit: String
)

data class FollowupItem(
    val followupId: Int,
    val visitId: Int,
    val customerCode: String,
    val customerName: String,
    val followupDate: String,
    val priority: String,
    val assignedTo: String,
    val status: String,
    val notes: String
)

data class CommitmentItem(
    val commitmentId: Int,
    val accountCode: String,
    val accountName: String,
    val promisedDate: String,
    val promisedAmount: Double,
    val status: String,
    val assignedRep: String,
    val notes: String = ""
)

data class OutboxItem(
    val clientUuid: String,
    val entityType: String,
    val payloadJson: String,
    val queuedAt: String,
    val lastError: String = ""
)

data class SimpleRowItem(
    val id: String,
    val title: String,
    val subtitle: String
)

data class SyncSummary(
    val applied: Int,
    val duplicates: Int,
    val rejected: Int,
    val error: String? = null
)

data class TodayVisitSummaryItem(
    val kind: String,
    val id: Int,
    val customerCode: String,
    val customerName: String,
    val scheduledDate: String,
    val status: String
)

data class MilestoneSummary(
    val scopeMode: String = "Associate",
    val monthLabel: String = "",
    val monthlyTarget: Double? = null,
    val monthlyAchieved: Double = 0.0,
    val monthlyPct: Double? = null,
    val quarterLabel: String = "",
    val quarterlyTarget: Double? = null,
    val quarterlyAchieved: Double = 0.0,
    val quarterlyPct: Double? = null,
    val fyLabel: String = "FY2627",
    val fyTarget: Double? = null,
    val fyAchieved: Double = 0.0,
    val fyPct: Double? = null
)

data class AssociateSummary(
    val associateName: String = "",
    val todayDate: String = "",
    val todayTicketsDue: Int = 0,
    val todayOverdueTickets: Int = 0,
    val todayScheduledDue: Int = 0,
    val todayAssignedTotal: Int = 0,
    val todayCompleted: Int = 0,
    val visitsCompletedTillToday: Int = 0,
    val visitsDueNotCompleted: Int = 0,
    val productiveVisitsCount: Int = 0,
    val visitSuccessPct: Double = 0.0,
    val todayVisitItems: List<TodayVisitSummaryItem> = emptyList(),
    val salesTargetAssigned: Double? = null,
    val salesTargetAchieved: Double = 0.0,
    val targetAchievementPct: Double? = null,
    val visitTargetAssigned: Int? = null,
    val visitsAchieved: Int = 0,
    val milestones: MilestoneSummary = MilestoneSummary()
)

data class FastMovingItem(
    val productCode: String,
    val productName: String,
    val unit: String = "",
    val salesDays90d: Int = 0,
    val salesQty90d: Double = 0.0,
    val closingQty: Double = 0.0,
    val stockCoverageDays: Double? = null,
    val stockAlertSeverity: String = "Normal"
)

data class MrSummary(
    val totalPurchaseValue: Double = 0.0,
    val totalActualSale: Double = 0.0,
    val totalCogs: Double = 0.0,
    val totalGrossProfit: Double = 0.0,
    val profitPct: Double = 0.0,
    val skuCount: Int = 0,
    val customerCount: Int = 0,
    val movementCount: Int = 0,
    val urgentRestockCount: Int = 0
)

data class MrTraceItem(
    val txDate: String,
    val movementType: String,
    val company: String,
    val productCode: String,
    val productName: String,
    val batchNumber: String,
    val qtyIn: Double,
    val qtyOut: Double,
    val value: Double,
    val supplierName: String,
    val customerName: String
)

data class MrCustomerForecastItem(
    val customerCode: String,
    val customerName: String,
    val city: String,
    val area: String,
    val daysSinceLastOrder: Int,
    val activeMonths: Int,
    val totalActualSales: Double,
    val avgMonthlyWorth: Double,
    val projectedYearlyWorth: Double,
    val recent3mAvg: Double,
    val trendPct: Double,
    val customerPersona: String,
    val investmentPriority: String,
    val suggestedScheme: String = "",
    val eligibleSchemeSkus: String = ""
)

data class MrDemandItem(
    val company: String,
    val productCode: String,
    val productName: String,
    val unit: String,
    val avgMonthlyPurchaseQty: Double,
    val avgMonthlySaleQty: Double,
    val predictedNextMonthDemand: Double,
    val currentClosingStock: Double,
    val stockCoverageMonths: Double?,
    val recommendedStockistOrderQty: Double,
    val stockistAction: String
)

data class MrProfitItem(
    val company: String,
    val productCode: String,
    val productName: String,
    val unit: String,
    val netPurchaseQty: Double,
    val netSaleQty: Double,
    val purchaseValue: Double,
    val cogsValue: Double,
    val actualSaleValue: Double,
    val grossProfit: Double,
    val profitPct: Double?
)

data class MrSaleLedgerItem(
    val txDate: String,
    val month: String,
    val company: String,
    val productCode: String,
    val productName: String,
    val customerCode: String,
    val customerName: String,
    val qty: Double,
    val value: Double
)

data class MrMonthlyStatusItem(
    val month: String,
    val purchaseQty: Double,
    val purchaseValue: Double,
    val saleQty: Double,
    val actualSaleValue: Double,
    val cogsValue: Double,
    val grossProfit: Double,
    val profitPct: Double,
    val activeSkus: Int,
    val activeCustomers: Int
)

data class MrPack(
    val assignedCompanies: List<String> = emptyList(),
    val assignedTraits: List<String> = emptyList(),
    val summary: MrSummary = MrSummary(),
    val traceability: List<MrTraceItem> = emptyList(),
    val salesLedger: List<MrSaleLedgerItem> = emptyList(),
    val monthlyStatus: List<MrMonthlyStatusItem> = emptyList(),
    val customerForecasts: List<MrCustomerForecastItem> = emptyList(),
    val demandForecasts: List<MrDemandItem> = emptyList(),
    val itemProfitability: List<MrProfitItem> = emptyList()
)

data class BootstrapPack(
    val syncedAt: String,
    val snapshotKey: String,
    val cutoffDate: String,
    val customers: List<ChemistItem>,
    val openFollowups: List<FollowupItem>,
    val openCommitments: List<CommitmentItem>,
    val recentVisits: List<SimpleRowItem>,
    val scorecardRows: List<String>,
    val expiryBatches: List<ExpiryBatchItem>,
    val partyLedgers: List<PartyLedgerItem>,
    val impersonatableUsers: List<ImpersonatableUser> = emptyList(),
    val assignedActions: List<AssignedActionItem> = emptyList(),
    val scheduledVisits: List<ScheduledVisitItem> = emptyList(),
    val visitTickets: List<VisitTicketItem> = emptyList(),
    val messageTemplates: List<MessageTemplateItem> = emptyList(),
    val catalog: List<CatalogSkuItem> = emptyList(),
    val recentActivity: List<SimpleRowItem> = emptyList(),
    val fastMovingItems: List<FastMovingItem> = emptyList(),
    val associateSummary: AssociateSummary? = null,
    val mrPack: MrPack? = null,
    val productPhotos: Map<String, String> = emptyMap(),
    val partyStatusOptions: List<String> = listOf(
        "Pending",
        "In Progress",
        "Contacted",
        "Order Received",
        "Payment Promised",
        "Completed",
        "Deferred"
    ),
    val commitmentStatusOptions: List<String> = listOf(
        "Open",
        "Fulfilled",
        "Broken",
        "Rescheduled",
        "Cancelled"
    )
)

data class MessagingGatewayInfo(
    val gatewayMode: String = "waha",
    val webhookEnabled: Boolean = false,
    val wahaBaseUrl: String = "",
    val wahaSession: String = "default",
    val hasWahaKey: Boolean = false,
    val hasAaraKey: Boolean = false
)

data class WahaStatusInfo(
    val ok: Boolean = false,
    val status: String = "UNKNOWN",
    val meId: String = "",
    val meName: String = "",
    val qrBase64: String? = null,
    val error: String? = null
)

data class MessagingRuleItem(
    val ruleId: Int,
    val name: String,
    val campaignType: String,
    val areaFilter: String = "",
    val segmentFilter: String = "",
    val minOverdue: Double = 0.0,
    val minDaysSince: Int = 0,
    val templateName: String = "",
    val schemeDetails: String = "",
    val offerSkus: String = "",
    val scheduleType: String = "Daily",
    val runDay: String = "ALL",
    val runTime: String = "09:30",
    val deliveryMode: String = "Queue & Webhook If Enabled",
    val createFollowupTask: Boolean = true,
    val isActive: Boolean = true,
    val lastRunAt: String = "",
    val lastRunStatus: String = ""
)

data class MessagingTemplateFullItem(
    val templateId: Int,
    val name: String,
    val campaignType: String,
    val targetSegment: String,
    val messageBody: String,
    val isActive: Boolean = true
)

data class MessagingLogItem(
    val msgId: Int,
    val customerCode: String,
    val customerName: String,
    val recipientPhone: String,
    val segment: String,
    val campaignType: String,
    val templateName: String,
    val messageText: String,
    val channel: String,
    val status: String,
    val dispatchedBy: String,
    val dispatchedAt: String,
    val errorMessage: String = ""
)

data class MessagingAudienceItem(
    val customerCode: String,
    val customerName: String,
    val area: String,
    val segment: String,
    val whatsappNumber: String,
    val overdueAmount: Double,
    val daysSinceOrder: Int,
    val assignedRep: String,
    val templateName: String,
    val renderedMessage: String
)

data class MessagingAudienceResult(
    val snapshotKey: String = "",
    val total: Int = 0,
    val withPhone: Int = 0,
    val overdueSum: Double = 0.0,
    val items: List<MessagingAudienceItem> = emptyList()
)

data class MessagingOverview(
    val isRep: Boolean = false,
    val snapshotKey: String = "",
    val campaignTypes: List<String> = emptyList(),
    val segmentOptions: List<String> = emptyList(),
    val areas: List<String> = emptyList(),
    val segments: List<String> = emptyList(),
    val gateway: MessagingGatewayInfo = MessagingGatewayInfo(),
    val wahaStatus: WahaStatusInfo = WahaStatusInfo(),
    val templates: List<MessagingTemplateFullItem> = emptyList(),
    val rules: List<MessagingRuleItem> = emptyList(),
    val logs: List<MessagingLogItem> = emptyList(),
    val repDigestText: String = "",
    val repTicketsDue: Int = 0,
    val repTasksDue: Int = 0
)
