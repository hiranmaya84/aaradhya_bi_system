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
    val financialRiskBand: String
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
    val lastOrder: LastTxnInfo? = null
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
    val assignedRep: String
)

data class OutboxItem(
    val clientUuid: String,
    val entityType: String,
    val payloadJson: String,
    val queuedAt: String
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
    val impersonatableUsers: List<ImpersonatableUser> = emptyList()
)
