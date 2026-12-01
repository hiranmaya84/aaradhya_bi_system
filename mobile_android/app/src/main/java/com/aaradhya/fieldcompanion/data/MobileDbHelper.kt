package com.aaradhya.fieldcompanion.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import com.aaradhya.fieldcompanion.model.BootstrapPack
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.CommitmentItem
import com.aaradhya.fieldcompanion.model.ExpiryBatchItem
import com.aaradhya.fieldcompanion.model.FollowupItem
import com.aaradhya.fieldcompanion.model.ImpersonatableUser
import com.aaradhya.fieldcompanion.model.LastTxnInfo
import com.aaradhya.fieldcompanion.model.LedgerAdjustmentItem
import com.aaradhya.fieldcompanion.model.OpenBillItem
import com.aaradhya.fieldcompanion.model.OutboxItem
import com.aaradhya.fieldcompanion.model.PartyLedgerItem
import com.aaradhya.fieldcompanion.model.SimpleRowItem
import org.json.JSONArray
import org.json.JSONObject
import java.text.NumberFormat
import java.util.Locale

class MobileDbHelper(context: Context) :
    SQLiteOpenHelper(context, "aaradhya_field_cache.sqlite", null, 1) {

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """CREATE TABLE pack_cache (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        db.execSQL(
            """CREATE TABLE sync_outbox (
                client_uuid TEXT PRIMARY KEY,
                entity_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                queued_at TEXT NOT NULL
            )"""
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit

    fun saveBootstrapJson(rawJson: String, updatedAt: String) {
        val db = writableDatabase
        val cv = ContentValues().apply {
            put("id", 1)
            put("payload_json", rawJson)
            put("updated_at", updatedAt)
        }
        db.insertWithOnConflict("pack_cache", null, cv, SQLiteDatabase.CONFLICT_REPLACE)
    }

    fun loadBootstrapPack(): BootstrapPack? {
        val db = readableDatabase
        db.rawQuery("SELECT payload_json FROM pack_cache WHERE id = 1", null).use { cur ->
            if (!cur.moveToFirst()) return null
            val raw = cur.getString(0)
            return parseBootstrapJson(raw)
        }
    }

    fun enqueueOutbox(item: OutboxItem) {
        val cv = ContentValues().apply {
            put("client_uuid", item.clientUuid)
            put("entity_type", item.entityType)
            put("payload_json", item.payloadJson)
            put("queued_at", item.queuedAt)
        }
        writableDatabase.insertWithOnConflict("sync_outbox", null, cv, SQLiteDatabase.CONFLICT_REPLACE)
    }

    fun getOutbox(): List<OutboxItem> {
        val out = mutableListOf<OutboxItem>()
        readableDatabase.rawQuery(
            "SELECT client_uuid, entity_type, payload_json, queued_at FROM sync_outbox ORDER BY queued_at ASC",
            null
        ).use { cur ->
            while (cur.moveToNext()) {
                out.add(
                    OutboxItem(
                        clientUuid = cur.getString(0),
                        entityType = cur.getString(1),
                        payloadJson = cur.getString(2),
                        queuedAt = cur.getString(3)
                    )
                )
            }
        }
        return out
    }

    fun deleteOutboxIds(clientUuids: List<String>) {
        if (clientUuids.isEmpty()) return
        val db = writableDatabase
        db.beginTransaction()
        try {
            for (cid in clientUuids) {
                db.delete("sync_outbox", "client_uuid = ?", arrayOf(cid))
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    fun markFollowupRemovedLocally(followupId: Int) {
        val db = readableDatabase
        val raw = db.rawQuery("SELECT payload_json, updated_at FROM pack_cache WHERE id = 1", null).use { cur ->
            if (!cur.moveToFirst()) return
            cur.getString(0) to cur.getString(1)
        }
        try {
            val root = JSONObject(raw.first)
            val arr = root.optJSONArray("open_followups") ?: return
            val kept = JSONArray()
            for (i in 0 until arr.length()) {
                val obj = arr.getJSONObject(i)
                if (obj.optInt("followup_id") != followupId) kept.put(obj)
            }
            root.put("open_followups", kept)
            saveBootstrapJson(root.toString(), raw.second)
        } catch (_: Exception) {
        }
    }

    companion object {
        private val inrFmt = NumberFormat.getNumberInstance(Locale("en", "IN")).apply {
            maximumFractionDigits = 2
        }

        fun formatInr(value: Double?): String =
            if (value == null) "N/A" else "INR ${inrFmt.format(value)}"

        private fun parseLastTxn(o: JSONObject?): LastTxnInfo? {
            if (o == null) return null
            return LastTxnInfo(
                date = o.optString("date"),
                amount = o.optDouble("amount", 0.0),
                billNo = o.optString("bill_no"),
                voucherNo = o.optString("voucher_no"),
                days = if (o.isNull("days")) null else o.optInt("days")
            )
        }

        fun parseBootstrapJson(raw: String): BootstrapPack {
            val root = JSONObject(raw)
            val snap = root.optJSONObject("snapshot")
            val snapKey = snap?.optString("snapshot_key") ?: ""
            val cutoff = snap?.optString("cutoff_date") ?: "No snapshot"

            val custArr = root.optJSONArray("customers") ?: JSONArray()
            val customers = ArrayList<ChemistItem>(custArr.length())
            for (i in 0 until custArr.length()) {
                val o = custArr.getJSONObject(i)
                customers.add(
                    ChemistItem(
                        code = o.optString("code"),
                        customerName = o.optString("customer_name"),
                        city = o.optString("city"),
                        area = o.optString("area"),
                        assignedRep = o.optString("assigned_rep"),
                        territory = o.optString("territory"),
                        daysSince = o.optInt("days_since", 0),
                        lastPurchase = o.optString("last_purchase"),
                        segment = o.optString("segment"),
                        totalSales = o.optDouble("total_sales", 0.0),
                        reconciliationStatus = o.optString("reconciliation_status"),
                        verifiedOverdue = if (o.isNull("verified_overdue")) null else o.optDouble("verified_overdue"),
                        bucket90Plus = if (o.isNull("bucket_90_plus")) null else o.optDouble("bucket_90_plus"),
                        financialRiskBand = o.optString("financial_risk_band")
                    )
                )
            }

            val fupArr = root.optJSONArray("open_followups") ?: JSONArray()
            val followups = ArrayList<FollowupItem>(fupArr.length())
            for (i in 0 until fupArr.length()) {
                val o = fupArr.getJSONObject(i)
                followups.add(
                    FollowupItem(
                        followupId = o.optInt("followup_id"),
                        visitId = o.optInt("visit_id"),
                        customerCode = o.optString("customer_code"),
                        customerName = o.optString("customer_name"),
                        followupDate = o.optString("followup_date"),
                        priority = o.optString("priority"),
                        assignedTo = o.optString("assigned_to"),
                        status = o.optString("status"),
                        notes = o.optString("notes")
                    )
                )
            }

            val commArr = root.optJSONArray("open_commitments") ?: JSONArray()
            val comms = ArrayList<CommitmentItem>(commArr.length())
            for (i in 0 until commArr.length()) {
                val o = commArr.getJSONObject(i)
                comms.add(
                    CommitmentItem(
                        commitmentId = o.optInt("commitment_id"),
                        accountCode = o.optString("account_code"),
                        accountName = o.optString("account_name"),
                        promisedDate = o.optString("promised_date"),
                        promisedAmount = o.optDouble("promised_amount", 0.0),
                        status = o.optString("status"),
                        assignedRep = o.optString("assigned_rep")
                    )
                )
            }

            val visArr = root.optJSONArray("recent_visits") ?: JSONArray()
            val visits = ArrayList<SimpleRowItem>(visArr.length())
            for (i in 0 until visArr.length()) {
                val o = visArr.getJSONObject(i)
                visits.add(
                    SimpleRowItem(
                        id = o.optString("visit_id"),
                        title = "${o.optString("customer_name")} · ${o.optString("outcome")}",
                        subtitle = "${o.optString("visit_date")} • ${o.optString("purpose")} • ${formatInr(o.optDouble("order_value", 0.0))}"
                    )
                )
            }

            val scArr = root.optJSONArray("rep_scorecard") ?: JSONArray()
            val scRows = ArrayList<String>(scArr.length())
            for (i in 0 until scArr.length()) {
                val o = scArr.getJSONObject(i)
                val rep = o.optString("salesman_code")
                val ach = if (o.isNull("target_achievement_pct")) "N/A" else "${o.optDouble("target_achievement_pct")}%"
                val net = formatInr(o.optDouble("net_sales", 0.0))
                val visCnt = o.optInt("visits_logged", 0)
                scRows.add("$rep\nTarget Achievement: $ach  |  Net Sales: $net\nLogged Visits: $visCnt")
            }

            val exArr = root.optJSONArray("priority_expiry_batches") ?: JSONArray()
            val expiry = ArrayList<ExpiryBatchItem>(exArr.length())
            for (i in 0 until exArr.length()) {
                val o = exArr.getJSONObject(i)
                expiry.add(
                    ExpiryBatchItem(
                        productCode = o.optString("product_code"),
                        productName = o.optString("product_name"),
                        batchNumber = o.optString("batch_number"),
                        expiryDate = o.optString("expiry_date"),
                        daysToExpiry = if (o.isNull("days_to_expiry")) null else o.optInt("days_to_expiry"),
                        expiryBucket = o.optString("expiry_bucket"),
                        quantity = o.optDouble("quantity", 0.0),
                        unit = o.optString("unit")
                    )
                )
            }

            val ledArr = root.optJSONArray("party_ledgers") ?: JSONArray()
            val ledgers = ArrayList<PartyLedgerItem>(ledArr.length())
            for (i in 0 until ledArr.length()) {
                val o = ledArr.getJSONObject(i)
                val bObj = o.optJSONObject("buckets") ?: JSONObject()
                val billsArr = o.optJSONArray("open_bills") ?: JSONArray()
                val bills = ArrayList<OpenBillItem>(billsArr.length())
                for (bi in 0 until billsArr.length()) {
                    val bo = billsArr.getJSONObject(bi)
                    bills.add(
                        OpenBillItem(
                            vcn = bo.optString("vcn"),
                            voucher = bo.optString("voucher"),
                            invtype = bo.optString("invtype"),
                            invoiceDate = bo.optString("invoice_date"),
                            dueDate = bo.optString("due_date"),
                            originalAmount = bo.optDouble("original_amount", 0.0),
                            outstandingBalance = bo.optDouble("outstanding_balance", 0.0),
                            overdueDays = bo.optInt("overdue_days", 0),
                            ageingBucket = bo.optString("ageing_bucket")
                        )
                    )
                }
                val adjArr = o.optJSONArray("adjustments") ?: JSONArray()
                val adjs = ArrayList<LedgerAdjustmentItem>(adjArr.length())
                for (ai in 0 until adjArr.length()) {
                    val ao = adjArr.getJSONObject(ai)
                    adjs.add(
                        LedgerAdjustmentItem(
                            voucher = ao.optString("voucher"),
                            txDate = ao.optString("tx_date"),
                            bookCode = ao.optString("book_code"),
                            classification = ao.optString("classification"),
                            signedAmount = ao.optDouble("signed_amount", 0.0),
                            unallocatedAmount = ao.optDouble("unallocated_amount", 0.0)
                        )
                    )
                }
                ledgers.add(
                    PartyLedgerItem(
                        accountCode = o.optString("account_code"),
                        accountName = o.optString("account_name"),
                        accountGroup = o.optString("account_group"),
                        assignedRep = o.optString("assigned_rep"),
                        territory = o.optString("territory"),
                        reportingDate = o.optString("reporting_date"),
                        reconciliationStatus = o.optString("reconciliation_status"),
                        ledgerOpening = o.optDouble("ledger_opening", 0.0),
                        ledgerDebits = o.optDouble("ledger_debits", 0.0),
                        ledgerCredits = o.optDouble("ledger_credits", 0.0),
                        ledgerClosing = o.optDouble("ledger_closing", 0.0),
                        openBillOutstanding = o.optDouble("open_bill_outstanding", 0.0),
                        unallocatedAdvances = o.optDouble("unallocated_advances", 0.0),
                        unallocatedCredits = o.optDouble("unallocated_credits", 0.0),
                        reconciliationDiff = o.optDouble("reconciliation_diff", 0.0),
                        verifiedOverdue = if (o.isNull("verified_overdue")) null else o.optDouble("verified_overdue"),
                        financialRiskBand = o.optString("financial_risk_band"),
                        bucketNotDue = bObj.optDouble("not_due", 0.0),
                        bucketCurrent = bObj.optDouble("current", 0.0),
                        bucket1To30 = bObj.optDouble("d1_30", 0.0),
                        bucket31To60 = bObj.optDouble("d31_60", 0.0),
                        bucket61To90 = bObj.optDouble("d61_90", 0.0),
                        bucket90Plus = bObj.optDouble("d90_plus", 0.0),
                        openBills = bills,
                        adjustments = adjs,
                        lastPayment = parseLastTxn(o.optJSONObject("last_payment")),
                        lastOrder = parseLastTxn(o.optJSONObject("last_order"))
                    )
                )
            }

            val impArr = root.optJSONArray("impersonatable_users") ?: JSONArray()
            val impUsers = ArrayList<ImpersonatableUser>(impArr.length())
            for (ii in 0 until impArr.length()) {
                val iu = impArr.getJSONObject(ii)
                impUsers.add(
                    ImpersonatableUser(
                        username = iu.optString("username"),
                        displayName = iu.optString("display_name"),
                        role = iu.optString("role")
                    )
                )
            }

            return BootstrapPack(
                syncedAt = root.optString("synced_at"),
                snapshotKey = snapKey,
                cutoffDate = cutoff,
                customers = customers,
                openFollowups = followups,
                openCommitments = comms,
                recentVisits = visits,
                scorecardRows = scRows,
                expiryBatches = expiry,
                partyLedgers = ledgers,
                impersonatableUsers = impUsers
            )
        }
    }
}
