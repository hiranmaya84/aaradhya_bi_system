package com.aaradhya.fieldcompanion.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import com.aaradhya.fieldcompanion.model.AssignedActionItem
import com.aaradhya.fieldcompanion.model.AssociateSummary
import com.aaradhya.fieldcompanion.model.BootstrapPack
import com.aaradhya.fieldcompanion.model.CatalogSkuItem
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.CommitmentItem
import com.aaradhya.fieldcompanion.model.CreditGuardInfo
import com.aaradhya.fieldcompanion.model.ExpiryBatchItem
import com.aaradhya.fieldcompanion.model.FastMovingItem
import com.aaradhya.fieldcompanion.model.FollowupItem
import com.aaradhya.fieldcompanion.model.ImpersonatableUser
import com.aaradhya.fieldcompanion.model.LastTxnInfo
import com.aaradhya.fieldcompanion.model.LedgerAdjustmentItem
import com.aaradhya.fieldcompanion.model.MessageTemplateItem
import com.aaradhya.fieldcompanion.model.MilestoneSummary
import com.aaradhya.fieldcompanion.model.MrCustomerForecastItem
import com.aaradhya.fieldcompanion.model.MrDemandItem
import com.aaradhya.fieldcompanion.model.MrMonthlyStatusItem
import com.aaradhya.fieldcompanion.model.MrPack
import com.aaradhya.fieldcompanion.model.MrProfitItem
import com.aaradhya.fieldcompanion.model.MrSaleLedgerItem
import com.aaradhya.fieldcompanion.model.MrSummary
import com.aaradhya.fieldcompanion.model.MrTraceItem
import com.aaradhya.fieldcompanion.model.OpenBillItem
import com.aaradhya.fieldcompanion.model.OutboxItem
import com.aaradhya.fieldcompanion.model.PartyLedgerItem
import com.aaradhya.fieldcompanion.model.ScheduledVisitItem
import com.aaradhya.fieldcompanion.model.SimpleRowItem
import com.aaradhya.fieldcompanion.model.TodayVisitSummaryItem
import com.aaradhya.fieldcompanion.model.VisitTicketItem
import org.json.JSONArray
import org.json.JSONObject
import java.text.NumberFormat
import java.util.Locale

class MobileDbHelper(context: Context) :
    SQLiteOpenHelper(context, "aaradhya_field_cache.sqlite", null, 12) {

    override fun onCreate(db: SQLiteDatabase) {
        createOutboxTable(db)
        createNormalizedCacheTables(db)
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        if (oldVersion < 2) {
            try {
                db.execSQL("ALTER TABLE sync_outbox ADD COLUMN last_error TEXT NOT NULL DEFAULT ''")
            } catch (_: Exception) {
            }
        }
        if (oldVersion < 3) {
            createNormalizedCacheTables(db)
            try {
                val legacyRaw = db.rawQuery(
                    "SELECT payload_json, updated_at FROM pack_cache WHERE id = 1",
                    null
                ).use { cur ->
                    if (cur.moveToFirst()) cur.getString(0) to cur.getString(1) else null
                }
                if (legacyRaw != null) {
                    writeBootstrapIntoNormalizedTables(db, legacyRaw.first, legacyRaw.second)
                }
                db.execSQL("DROP TABLE IF EXISTS pack_cache")
            } catch (_: Exception) {
            }
        }
        if (oldVersion < 4) {
            for (stmt in listOf(
                "ALTER TABLE pack_meta ADD COLUMN scheduled_visits_json TEXT NOT NULL DEFAULT '[]'",
                "ALTER TABLE pack_meta ADD COLUMN message_templates_json TEXT NOT NULL DEFAULT '[]'",
                "ALTER TABLE cached_customers ADD COLUMN first_visit_date TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE cached_customers ADD COLUMN visit_gap_days INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE cached_customers ADD COLUMN next_visit_date TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE cached_customers ADD COLUMN whatsapp_number TEXT NOT NULL DEFAULT ''"
            )) {
                try {
                    db.execSQL(stmt)
                } catch (_: Exception) {
                }
            }
        }
        if (oldVersion < 5) {
            try {
                db.execSQL("ALTER TABLE pack_meta ADD COLUMN visit_tickets_json TEXT NOT NULL DEFAULT '[]'")
            } catch (_: Exception) {
            }
        }
        if (oldVersion < 7) {
            for (stmt in listOf(
                "ALTER TABLE pack_meta ADD COLUMN catalog_json TEXT NOT NULL DEFAULT '[]'",
                "ALTER TABLE pack_meta ADD COLUMN recent_activity_json TEXT NOT NULL DEFAULT '[]'",
                "ALTER TABLE cached_customers ADD COLUMN credit_guard_json TEXT NOT NULL DEFAULT '{}'"
            )) {
                try {
                    db.execSQL(stmt)
                } catch (_: Exception) {
                }
            }
        }
        if (oldVersion < 8) {
            for (stmt in listOf(
                "ALTER TABLE pack_meta ADD COLUMN associate_summary_json TEXT NOT NULL DEFAULT '{}'",
                "ALTER TABLE cached_customers ADD COLUMN store_lat REAL",
                "ALTER TABLE cached_customers ADD COLUMN store_lng REAL",
                "ALTER TABLE cached_customers ADD COLUMN geofence_radius_m INTEGER NOT NULL DEFAULT 150"
            )) {
                try {
                    db.execSQL(stmt)
                } catch (_: Exception) {
                }
            }
        }
        if (oldVersion < 9) {
            try {
                db.execSQL("ALTER TABLE cached_customers ADD COLUMN reward_delivered_json TEXT NOT NULL DEFAULT '[]'")
            } catch (_: Exception) {
            }
        }
        if (oldVersion < 10) {
            try {
                db.execSQL("ALTER TABLE pack_meta ADD COLUMN fast_moving_json TEXT NOT NULL DEFAULT '[]'")
            } catch (_: Exception) {
            }
        }
        if (oldVersion < 11) {
            try {
                db.execSQL("ALTER TABLE pack_meta ADD COLUMN mr_pack_json TEXT NOT NULL DEFAULT '{}'")
            } catch (_: Exception) {
            }
        }
        if (oldVersion < 12) {
            try {
                db.execSQL("ALTER TABLE pack_meta ADD COLUMN product_photos_json TEXT NOT NULL DEFAULT '{}'")
            } catch (_: Exception) {
            }
        }
    }

    private fun createOutboxTable(db: SQLiteDatabase) {
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS sync_outbox (
                client_uuid TEXT PRIMARY KEY,
                entity_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                queued_at TEXT NOT NULL,
                last_error TEXT NOT NULL DEFAULT ''
            )"""
        )
    }

    private fun createNormalizedCacheTables(db: SQLiteDatabase) {
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS pack_meta (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                synced_at TEXT NOT NULL,
                snapshot_key TEXT NOT NULL,
                cutoff_date TEXT NOT NULL,
                scorecard_json TEXT NOT NULL,
                party_status_opts_json TEXT NOT NULL,
                comm_status_opts_json TEXT NOT NULL,
                imp_users_json TEXT NOT NULL,
                recent_visits_json TEXT NOT NULL,
                scheduled_visits_json TEXT NOT NULL DEFAULT '[]',
                visit_tickets_json TEXT NOT NULL DEFAULT '[]',
                message_templates_json TEXT NOT NULL DEFAULT '[]',
                catalog_json TEXT NOT NULL DEFAULT '[]',
                recent_activity_json TEXT NOT NULL DEFAULT '[]',
                associate_summary_json TEXT NOT NULL DEFAULT '{}',
                fast_moving_json TEXT NOT NULL DEFAULT '[]',
                mr_pack_json TEXT NOT NULL DEFAULT '{}',
                product_photos_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL
            )"""
        )
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS cached_customers (
                sort_ord INTEGER NOT NULL,
                code TEXT PRIMARY KEY,
                customer_name TEXT NOT NULL,
                city TEXT NOT NULL,
                area TEXT NOT NULL,
                assigned_rep TEXT NOT NULL,
                territory TEXT NOT NULL,
                days_since INTEGER NOT NULL,
                last_purchase TEXT NOT NULL,
                segment TEXT NOT NULL,
                total_sales REAL NOT NULL,
                reconciliation_status TEXT NOT NULL,
                verified_overdue REAL,
                bucket_90_plus REAL,
                financial_risk_band TEXT NOT NULL,
                assignment_status TEXT NOT NULL,
                assignment_notes TEXT NOT NULL,
                status_updated_at TEXT NOT NULL,
                status_updated_by TEXT NOT NULL,
                first_visit_date TEXT NOT NULL DEFAULT '',
                visit_gap_days INTEGER NOT NULL DEFAULT 0,
                next_visit_date TEXT NOT NULL DEFAULT '',
                whatsapp_number TEXT NOT NULL DEFAULT '',
                top_skus_json TEXT NOT NULL,
                credit_guard_json TEXT NOT NULL DEFAULT '{}',
                store_lat REAL,
                store_lng REAL,
                geofence_radius_m INTEGER NOT NULL DEFAULT 150,
                reward_delivered_json TEXT NOT NULL DEFAULT '[]'
            )"""
        )
        db.execSQL("CREATE INDEX IF NOT EXISTS idx_cached_cust_ord ON cached_customers(sort_ord)")
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS cached_ledgers (
                sort_ord INTEGER NOT NULL,
                account_code TEXT PRIMARY KEY,
                account_name TEXT NOT NULL,
                account_group TEXT NOT NULL,
                assigned_rep TEXT NOT NULL,
                territory TEXT NOT NULL,
                reporting_date TEXT NOT NULL,
                reconciliation_status TEXT NOT NULL,
                ledger_opening REAL NOT NULL,
                ledger_debits REAL NOT NULL,
                ledger_credits REAL NOT NULL,
                ledger_closing REAL NOT NULL,
                open_bill_outstanding REAL NOT NULL,
                unallocated_advances REAL NOT NULL,
                unallocated_credits REAL NOT NULL,
                reconciliation_diff REAL NOT NULL,
                verified_overdue REAL,
                financial_risk_band TEXT NOT NULL,
                bucket_not_due REAL NOT NULL,
                bucket_current REAL NOT NULL,
                bucket_1_30 REAL NOT NULL,
                bucket_31_60 REAL NOT NULL,
                bucket_61_90 REAL NOT NULL,
                bucket_90_plus REAL NOT NULL,
                last_payment_json TEXT,
                last_order_json TEXT,
                total_open_bills INTEGER NOT NULL
            )"""
        )
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS cached_bills (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_code TEXT NOT NULL,
                vcn TEXT NOT NULL,
                voucher TEXT NOT NULL,
                invtype TEXT NOT NULL,
                invoice_date TEXT NOT NULL,
                due_date TEXT NOT NULL,
                original_amount REAL NOT NULL,
                outstanding_balance REAL NOT NULL,
                overdue_days INTEGER NOT NULL,
                ageing_bucket TEXT NOT NULL
            )"""
        )
        db.execSQL("CREATE INDEX IF NOT EXISTS idx_cached_bills_acc ON cached_bills(account_code)")
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS cached_adjustments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_code TEXT NOT NULL,
                voucher TEXT NOT NULL,
                tx_date TEXT NOT NULL,
                book_code TEXT NOT NULL,
                classification TEXT NOT NULL,
                signed_amount REAL NOT NULL,
                unallocated_amount REAL NOT NULL
            )"""
        )
        db.execSQL("CREATE INDEX IF NOT EXISTS idx_cached_adj_acc ON cached_adjustments(account_code)")
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS cached_expiry (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_code TEXT NOT NULL,
                product_name TEXT NOT NULL,
                batch_number TEXT NOT NULL,
                expiry_date TEXT NOT NULL,
                days_to_expiry INTEGER,
                expiry_bucket TEXT NOT NULL,
                quantity REAL NOT NULL,
                unit TEXT NOT NULL
            )"""
        )
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS cached_followups (
                followup_id INTEGER PRIMARY KEY,
                visit_id INTEGER NOT NULL,
                customer_code TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                followup_date TEXT NOT NULL,
                priority TEXT NOT NULL,
                assigned_to TEXT NOT NULL,
                status TEXT NOT NULL,
                notes TEXT NOT NULL
            )"""
        )
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS cached_commitments (
                commitment_id INTEGER PRIMARY KEY,
                account_code TEXT NOT NULL,
                account_name TEXT NOT NULL,
                promised_date TEXT NOT NULL,
                promised_amount REAL NOT NULL,
                status TEXT NOT NULL,
                assigned_rep TEXT NOT NULL,
                notes TEXT NOT NULL
            )"""
        )
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS cached_actions (
                action_id INTEGER PRIMARY KEY,
                customer_code TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                action_category TEXT NOT NULL,
                suggested_action TEXT NOT NULL,
                priority TEXT NOT NULL,
                status TEXT NOT NULL,
                assigned_to TEXT NOT NULL,
                due_date TEXT NOT NULL,
                notes TEXT NOT NULL
            )"""
        )
    }

    fun saveBootstrapJson(rawJson: String, updatedAt: String) {
        val db = writableDatabase
        db.beginTransaction()
        try {
            writeBootstrapIntoNormalizedTables(db, rawJson, updatedAt)
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    private fun writeBootstrapIntoNormalizedTables(db: SQLiteDatabase, rawJson: String, updatedAt: String) {
        val root = JSONObject(rawJson)
        val snap = root.optJSONObject("snapshot")
        val snapKey = snap?.optString("snapshot_key") ?: ""
        val cutoff = snap?.optString("cutoff_date") ?: "No snapshot"

        val recentActArr = JSONArray()
        val ords = root.optJSONArray("recent_orders") ?: JSONArray()
        for (i in 0 until minOf(ords.length(), 15)) {
            val o = ords.getJSONObject(i)
            recentActArr.put(
                JSONObject()
                    .put("id", "ord-${o.optInt("order_id")}")
                    .put("title", "Order #${o.optInt("order_id")} · ${o.optString("customer_name")} (${o.optString("status")})")
                    .put("subtitle", "${o.optString("order_date")} · Net ${formatInr(o.optDouble("estimated_net", 0.0))} (+${o.optDouble("total_free_qty", 0.0)} free)")
            )
        }
        val rcpts = root.optJSONArray("recent_receipts") ?: JSONArray()
        for (i in 0 until minOf(rcpts.length(), 15)) {
            val o = rcpts.getJSONObject(i)
            recentActArr.put(
                JSONObject()
                    .put("id", "rcpt-${o.optInt("receipt_id")}")
                    .put("title", "Receipt #${o.optInt("receipt_id")} · ${o.optString("customer_name")} (${o.optString("verification_status")})")
                    .put("subtitle", "${o.optString("collected_date")} · ${o.optString("payment_mode")} ${formatInr(o.optDouble("amount", 0.0))}")
            )
        }
        val clms = root.optJSONArray("recent_claims") ?: JSONArray()
        for (i in 0 until minOf(clms.length(), 10)) {
            val o = clms.getJSONObject(i)
            recentActArr.put(
                JSONObject()
                    .put("id", "clm-${o.optInt("claim_id")}")
                    .put("title", "Claim #${o.optInt("claim_id")} · ${o.optString("product_name")} (${o.optString("status")})")
                    .put("subtitle", "${o.optString("customer_name")} · Qty ${o.optDouble("qty", 0.0)} (${o.optString("reason")})")
            )
        }

        val metaCv = ContentValues().apply {
            put("id", 1)
            put("synced_at", root.optString("synced_at"))
            put("snapshot_key", snapKey)
            put("cutoff_date", cutoff)
            put("scorecard_json", (root.optJSONArray("rep_scorecard") ?: JSONArray()).toString())
            put("party_status_opts_json", (root.optJSONArray("party_status_options") ?: JSONArray()).toString())
            put("comm_status_opts_json", (root.optJSONArray("commitment_status_options") ?: JSONArray()).toString())
            put("imp_users_json", (root.optJSONArray("impersonatable_users") ?: JSONArray()).toString())
            put("recent_visits_json", (root.optJSONArray("recent_visits") ?: JSONArray()).toString())
            put("scheduled_visits_json", (root.optJSONArray("scheduled_visits") ?: JSONArray()).toString())
            put("visit_tickets_json", (root.optJSONArray("visit_tickets") ?: JSONArray()).toString())
            put("message_templates_json", (root.optJSONArray("message_templates") ?: JSONArray()).toString())
            put("catalog_json", (root.optJSONArray("catalog") ?: JSONArray()).toString())
            put("recent_activity_json", recentActArr.toString())
            put("associate_summary_json", (root.optJSONObject("associate_summary") ?: JSONObject()).toString())
            put("fast_moving_json", (root.optJSONArray("fast_moving_items") ?: JSONArray()).toString())
            put("mr_pack_json", (root.optJSONObject("mr_pack") ?: JSONObject()).toString())
            put("product_photos_json", (root.optJSONObject("product_photos") ?: JSONObject()).toString())
            put("updated_at", updatedAt)
        }
        db.insertWithOnConflict("pack_meta", null, metaCv, SQLiteDatabase.CONFLICT_REPLACE)

        for (tbl in listOf(
            "cached_customers",
            "cached_ledgers",
            "cached_bills",
            "cached_adjustments",
            "cached_expiry",
            "cached_followups",
            "cached_commitments",
            "cached_actions"
        )) {
            db.delete(tbl, null, null)
        }

        val custArr = root.optJSONArray("customers") ?: JSONArray()
        for (i in 0 until custArr.length()) {
            val o = custArr.getJSONObject(i)
            val cv = ContentValues().apply {
                put("sort_ord", i)
                put("code", o.optString("code"))
                put("customer_name", o.optString("customer_name"))
                put("city", o.optString("city"))
                put("area", o.optString("area"))
                put("assigned_rep", o.optString("assigned_rep"))
                put("territory", o.optString("territory"))
                put("days_since", o.optInt("days_since", 0))
                put("last_purchase", o.optString("last_purchase"))
                put("segment", o.optString("segment"))
                put("total_sales", o.optDouble("total_sales", 0.0))
                put("reconciliation_status", o.optString("reconciliation_status"))
                if (o.isNull("verified_overdue")) putNull("verified_overdue") else put("verified_overdue", o.optDouble("verified_overdue"))
                if (o.isNull("bucket_90_plus")) putNull("bucket_90_plus") else put("bucket_90_plus", o.optDouble("bucket_90_plus"))
                put("financial_risk_band", o.optString("financial_risk_band"))
                put("assignment_status", o.optString("assignment_status", "Pending"))
                put("assignment_notes", o.optString("assignment_notes", ""))
                put("status_updated_at", o.optString("status_updated_at", ""))
                put("status_updated_by", o.optString("status_updated_by", ""))
                put("first_visit_date", o.optString("first_visit_date", ""))
                put("visit_gap_days", o.optInt("visit_gap_days", 0))
                put("next_visit_date", o.optString("next_visit_date", ""))
                put("whatsapp_number", o.optString("whatsapp_number", ""))
                put("top_skus_json", (o.optJSONArray("top_skus") ?: JSONArray()).toString())
                put("credit_guard_json", (o.optJSONObject("credit_guard") ?: JSONObject()).toString())
                if (o.isNull("store_lat")) putNull("store_lat") else put("store_lat", o.optDouble("store_lat"))
                if (o.isNull("store_lng")) putNull("store_lng") else put("store_lng", o.optDouble("store_lng"))
                put("geofence_radius_m", o.optInt("geofence_radius_m", 150))
                val rwObj = o.optJSONObject("reward") ?: JSONObject()
                put("reward_delivered_json", (rwObj.optJSONArray("delivered_tiers") ?: JSONArray()).toString())
            }
            db.insertWithOnConflict("cached_customers", null, cv, SQLiteDatabase.CONFLICT_REPLACE)
        }

        val ledArr = root.optJSONArray("party_ledgers") ?: JSONArray()
        for (i in 0 until ledArr.length()) {
            val o = ledArr.getJSONObject(i)
            val bObj = o.optJSONObject("buckets") ?: JSONObject()
            val ac = o.optString("account_code")
            val billsArr = o.optJSONArray("open_bills") ?: JSONArray()
            val cv = ContentValues().apply {
                put("sort_ord", i)
                put("account_code", ac)
                put("account_name", o.optString("account_name"))
                put("account_group", o.optString("account_group"))
                put("assigned_rep", o.optString("assigned_rep"))
                put("territory", o.optString("territory"))
                put("reporting_date", o.optString("reporting_date"))
                put("reconciliation_status", o.optString("reconciliation_status"))
                put("ledger_opening", o.optDouble("ledger_opening", 0.0))
                put("ledger_debits", o.optDouble("ledger_debits", 0.0))
                put("ledger_credits", o.optDouble("ledger_credits", 0.0))
                put("ledger_closing", o.optDouble("ledger_closing", 0.0))
                put("open_bill_outstanding", o.optDouble("open_bill_outstanding", 0.0))
                put("unallocated_advances", o.optDouble("unallocated_advances", 0.0))
                put("unallocated_credits", o.optDouble("unallocated_credits", 0.0))
                put("reconciliation_diff", o.optDouble("reconciliation_diff", 0.0))
                if (o.isNull("verified_overdue")) putNull("verified_overdue") else put("verified_overdue", o.optDouble("verified_overdue"))
                put("financial_risk_band", o.optString("financial_risk_band"))
                put("bucket_not_due", bObj.optDouble("not_due", 0.0))
                put("bucket_current", bObj.optDouble("current", 0.0))
                put("bucket_1_30", bObj.optDouble("d1_30", 0.0))
                put("bucket_31_60", bObj.optDouble("d31_60", 0.0))
                put("bucket_61_90", bObj.optDouble("d61_90", 0.0))
                put("bucket_90_plus", bObj.optDouble("d90_plus", 0.0))
                put("last_payment_json", o.optJSONObject("last_payment")?.toString())
                put("last_order_json", o.optJSONObject("last_order")?.toString())
                put("total_open_bills", o.optInt("total_open_bills", billsArr.length()))
            }
            db.insertWithOnConflict("cached_ledgers", null, cv, SQLiteDatabase.CONFLICT_REPLACE)

            for (bi in 0 until billsArr.length()) {
                val bo = billsArr.getJSONObject(bi)
                db.insert("cached_bills", null, ContentValues().apply {
                    put("account_code", ac)
                    put("vcn", bo.optString("vcn"))
                    put("voucher", bo.optString("voucher"))
                    put("invtype", bo.optString("invtype"))
                    put("invoice_date", bo.optString("invoice_date"))
                    put("due_date", bo.optString("due_date"))
                    put("original_amount", bo.optDouble("original_amount", 0.0))
                    put("outstanding_balance", bo.optDouble("outstanding_balance", 0.0))
                    put("overdue_days", bo.optInt("overdue_days", 0))
                    put("ageing_bucket", bo.optString("ageing_bucket"))
                })
            }

            val adjArr = o.optJSONArray("adjustments") ?: JSONArray()
            for (ai in 0 until adjArr.length()) {
                val ao = adjArr.getJSONObject(ai)
                db.insert("cached_adjustments", null, ContentValues().apply {
                    put("account_code", ac)
                    put("voucher", ao.optString("voucher"))
                    put("tx_date", ao.optString("tx_date"))
                    put("book_code", ao.optString("book_code"))
                    put("classification", ao.optString("classification"))
                    put("signed_amount", ao.optDouble("signed_amount", 0.0))
                    put("unallocated_amount", ao.optDouble("unallocated_amount", 0.0))
                })
            }
        }

        val exArr = root.optJSONArray("priority_expiry_batches") ?: JSONArray()
        for (i in 0 until exArr.length()) {
            val o = exArr.getJSONObject(i)
            db.insert("cached_expiry", null, ContentValues().apply {
                put("product_code", o.optString("product_code"))
                put("product_name", o.optString("product_name"))
                put("batch_number", o.optString("batch_number"))
                put("expiry_date", o.optString("expiry_date"))
                if (o.isNull("days_to_expiry")) putNull("days_to_expiry") else put("days_to_expiry", o.optInt("days_to_expiry"))
                put("expiry_bucket", o.optString("expiry_bucket"))
                put("quantity", o.optDouble("quantity", 0.0))
                put("unit", o.optString("unit"))
            })
        }

        val fupArr = root.optJSONArray("open_followups") ?: JSONArray()
        for (i in 0 until fupArr.length()) {
            val o = fupArr.getJSONObject(i)
            db.insertWithOnConflict("cached_followups", null, ContentValues().apply {
                put("followup_id", o.optInt("followup_id"))
                put("visit_id", o.optInt("visit_id"))
                put("customer_code", o.optString("customer_code"))
                put("customer_name", o.optString("customer_name"))
                put("followup_date", o.optString("followup_date"))
                put("priority", o.optString("priority"))
                put("assigned_to", o.optString("assigned_to"))
                put("status", o.optString("status"))
                put("notes", o.optString("notes"))
            }, SQLiteDatabase.CONFLICT_REPLACE)
        }

        val commArr = root.optJSONArray("open_commitments") ?: JSONArray()
        for (i in 0 until commArr.length()) {
            val o = commArr.getJSONObject(i)
            db.insertWithOnConflict("cached_commitments", null, ContentValues().apply {
                put("commitment_id", o.optInt("commitment_id"))
                put("account_code", o.optString("account_code"))
                put("account_name", o.optString("account_name"))
                put("promised_date", o.optString("promised_date"))
                put("promised_amount", o.optDouble("promised_amount", 0.0))
                put("status", o.optString("status"))
                put("assigned_rep", o.optString("assigned_rep"))
                put("notes", o.optString("notes"))
            }, SQLiteDatabase.CONFLICT_REPLACE)
        }

        val actArr = root.optJSONArray("assigned_actions") ?: JSONArray()
        for (ai in 0 until actArr.length()) {
            val ao = actArr.getJSONObject(ai)
            db.insertWithOnConflict("cached_actions", null, ContentValues().apply {
                put("action_id", ao.optInt("action_id"))
                put("customer_code", ao.optString("customer_code"))
                put("customer_name", ao.optString("customer_name"))
                put("action_category", ao.optString("action_category"))
                put("suggested_action", ao.optString("suggested_action"))
                put("priority", ao.optString("priority"))
                put("status", ao.optString("status"))
                put("assigned_to", ao.optString("assigned_to"))
                put("due_date", ao.optString("due_date"))
                put("notes", ao.optString("notes"))
            }, SQLiteDatabase.CONFLICT_REPLACE)
        }
    }

    fun saveSingleLedgerBills(accountCode: String, billsJsonArray: JSONArray, totalOpenBills: Int) {
        val db = writableDatabase
        db.beginTransaction()
        try {
            db.delete("cached_bills", "UPPER(account_code) = UPPER(?)", arrayOf(accountCode))
            for (bi in 0 until billsJsonArray.length()) {
                val bo = billsJsonArray.getJSONObject(bi)
                db.insert("cached_bills", null, ContentValues().apply {
                    put("account_code", accountCode)
                    put("vcn", bo.optString("vcn"))
                    put("voucher", bo.optString("voucher"))
                    put("invtype", bo.optString("invtype"))
                    put("invoice_date", bo.optString("invoice_date"))
                    put("due_date", bo.optString("due_date"))
                    put("original_amount", bo.optDouble("original_amount", 0.0))
                    put("outstanding_balance", bo.optDouble("outstanding_balance", 0.0))
                    put("overdue_days", bo.optInt("overdue_days", 0))
                    put("ageing_bucket", bo.optString("ageing_bucket"))
                })
            }
            val cv = ContentValues().apply { put("total_open_bills", totalOpenBills) }
            db.update("cached_ledgers", cv, "UPPER(account_code) = UPPER(?)", arrayOf(accountCode))
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    fun loadBootstrapPack(): BootstrapPack? {
        val db = readableDatabase
        var syncedAt = ""
        var snapKey = ""
        var cutoff = "No snapshot"
        var scRaw = "[]"
        var pOptsRaw = "[]"
        var cOptsRaw = "[]"
        var impRaw = "[]"
        var visRaw = "[]"
        var schedRaw = "[]"
        var ticketRaw = "[]"
        var tplRaw = "[]"
        var catRaw = "[]"
        var actRaw = "[]"
        var assocRaw = "{}"
        var fmRaw = "[]"
        var mrRaw = "{}"
        var photosRaw = "{}"

        val hasMeta = db.rawQuery(
            """SELECT synced_at, snapshot_key, cutoff_date, scorecard_json, party_status_opts_json,
                      comm_status_opts_json, imp_users_json, recent_visits_json,
                      scheduled_visits_json, visit_tickets_json, message_templates_json,
                      catalog_json, recent_activity_json, associate_summary_json, fast_moving_json,
                      mr_pack_json, product_photos_json
               FROM pack_meta WHERE id = 1""",
            null
        ).use { cur ->
            if (!cur.moveToFirst()) return@use false
            syncedAt = cur.getString(0) ?: ""
            snapKey = cur.getString(1) ?: ""
            cutoff = cur.getString(2) ?: "No snapshot"
            scRaw = cur.getString(3) ?: "[]"
            pOptsRaw = cur.getString(4) ?: "[]"
            cOptsRaw = cur.getString(5) ?: "[]"
            impRaw = cur.getString(6) ?: "[]"
            visRaw = cur.getString(7) ?: "[]"
            schedRaw = cur.getString(8) ?: "[]"
            ticketRaw = cur.getString(9) ?: "[]"
            tplRaw = cur.getString(10) ?: "[]"
            catRaw = cur.getString(11) ?: "[]"
            actRaw = cur.getString(12) ?: "[]"
            assocRaw = cur.getString(13) ?: "{}"
            fmRaw = cur.getString(14) ?: "[]"
            mrRaw = cur.getString(15) ?: "{}"
            photosRaw = cur.getString(16) ?: "{}"
            true
        }
        if (!hasMeta) return null

        val customers = mutableListOf<ChemistItem>()
        db.rawQuery(
            """SELECT code, customer_name, city, area, assigned_rep, territory, days_since,
                      last_purchase, segment, total_sales, reconciliation_status, verified_overdue,
                      bucket_90_plus, financial_risk_band, assignment_status, assignment_notes,
                      status_updated_at, status_updated_by, first_visit_date, visit_gap_days,
                      next_visit_date, whatsapp_number, top_skus_json, credit_guard_json,
                      store_lat, store_lng, geofence_radius_m, reward_delivered_json
               FROM cached_customers ORDER BY sort_ord ASC""",
            null
        ).use { cur ->
            while (cur.moveToNext()) {
                val skuArr = try { JSONArray(cur.getString(22) ?: "[]") } catch (_: Exception) { JSONArray() }
                val topSkus = (0 until skuArr.length()).mapNotNull { i -> skuArr.optString(i).takeIf { it.isNotBlank() } }
                val cgObj = try { JSONObject(cur.getString(23) ?: "{}") } catch (_: Exception) { JSONObject() }
                val cg = CreditGuardInfo(
                    status = cgObj.optString("warning_level", "none"),
                    utilizationPct = if (cgObj.isNull("utilization_pct")) null else cgObj.optDouble("utilization_pct"),
                    creditLimit = if (cgObj.isNull("credit_limit")) null else cgObj.optDouble("credit_limit"),
                    totalOutstanding = cgObj.optDouble("ledger_closing", 0.0),
                    d90Plus = cgObj.optDouble("bucket_90_plus", 0.0),
                    warningMessage = cgObj.optString("reason", ""),
                    blockOrders = false
                )
                val rwDelivArr = try { JSONArray(cur.getString(27) ?: "[]") } catch (_: Exception) { JSONArray() }
                val rwDelivList = (0 until rwDelivArr.length()).map { rwDelivArr.optInt(it) }.filter { it > 0 }
                customers.add(
                    ChemistItem(
                        code = cur.getString(0),
                        customerName = cur.getString(1),
                        city = cur.getString(2),
                        area = cur.getString(3),
                        assignedRep = cur.getString(4),
                        territory = cur.getString(5),
                        daysSince = cur.getInt(6),
                        lastPurchase = cur.getString(7),
                        segment = cur.getString(8),
                        totalSales = cur.getDouble(9),
                        reconciliationStatus = cur.getString(10),
                        verifiedOverdue = if (cur.isNull(11)) null else cur.getDouble(11),
                        bucket90Plus = if (cur.isNull(12)) null else cur.getDouble(12),
                        financialRiskBand = cur.getString(13),
                        assignmentStatus = cur.getString(14),
                        assignmentNotes = cur.getString(15),
                        statusUpdatedAt = cur.getString(16),
                        statusUpdatedBy = cur.getString(17),
                        firstVisitDate = cur.getString(18) ?: "",
                        visitGapDays = cur.getInt(19),
                        nextVisitDate = cur.getString(20) ?: "",
                        whatsappNumber = cur.getString(21) ?: "",
                        topSkus = topSkus,
                        creditGuard = cg,
                        storeLat = if (cur.isNull(24)) null else cur.getDouble(24),
                        storeLng = if (cur.isNull(25)) null else cur.getDouble(25),
                        geofenceRadiusM = if (cur.isNull(26)) 150 else cur.getInt(26),
                        rewardDeliveredTiers = rwDelivList
                    )
                )
            }
        }

        val billsByAcc = HashMap<String, MutableList<OpenBillItem>>()
        db.rawQuery(
            """SELECT account_code, vcn, voucher, invtype, invoice_date, due_date,
                      original_amount, outstanding_balance, overdue_days, ageing_bucket
               FROM cached_bills ORDER BY id ASC""",
            null
        ).use { cur ->
            while (cur.moveToNext()) {
                val ac = cur.getString(0).uppercase()
                billsByAcc.getOrPut(ac) { mutableListOf() }.add(
                    OpenBillItem(
                        vcn = cur.getString(1),
                        voucher = cur.getString(2),
                        invtype = cur.getString(3),
                        invoiceDate = cur.getString(4),
                        dueDate = cur.getString(5),
                        originalAmount = cur.getDouble(6),
                        outstandingBalance = cur.getDouble(7),
                        overdueDays = cur.getInt(8),
                        ageingBucket = cur.getString(9)
                    )
                )
            }
        }

        val adjsByAcc = HashMap<String, MutableList<LedgerAdjustmentItem>>()
        db.rawQuery(
            """SELECT account_code, voucher, tx_date, book_code, classification, signed_amount, unallocated_amount
               FROM cached_adjustments ORDER BY id ASC""",
            null
        ).use { cur ->
            while (cur.moveToNext()) {
                val ac = cur.getString(0).uppercase()
                adjsByAcc.getOrPut(ac) { mutableListOf() }.add(
                    LedgerAdjustmentItem(
                        voucher = cur.getString(1),
                        txDate = cur.getString(2),
                        bookCode = cur.getString(3),
                        classification = cur.getString(4),
                        signedAmount = cur.getDouble(5),
                        unallocatedAmount = cur.getDouble(6)
                    )
                )
            }
        }

        val ledgers = mutableListOf<PartyLedgerItem>()
        db.rawQuery(
            """SELECT account_code, account_name, account_group, assigned_rep, territory, reporting_date,
                      reconciliation_status, ledger_opening, ledger_debits, ledger_credits, ledger_closing,
                      open_bill_outstanding, unallocated_advances, unallocated_credits, reconciliation_diff,
                      verified_overdue, financial_risk_band, bucket_not_due, bucket_current, bucket_1_30,
                      bucket_31_60, bucket_61_90, bucket_90_plus, last_payment_json, last_order_json, total_open_bills
               FROM cached_ledgers ORDER BY sort_ord ASC""",
            null
        ).use { cur ->
            while (cur.moveToNext()) {
                val ac = cur.getString(0)
                val acU = ac.uppercase()
                val lpObj = cur.getString(23)?.let { try { JSONObject(it) } catch (_: Exception) { null } }
                val loObj = cur.getString(24)?.let { try { JSONObject(it) } catch (_: Exception) { null } }
                val bills = billsByAcc[acU] ?: emptyList()
                ledgers.add(
                    PartyLedgerItem(
                        accountCode = ac,
                        accountName = cur.getString(1),
                        accountGroup = cur.getString(2),
                        assignedRep = cur.getString(3),
                        territory = cur.getString(4),
                        reportingDate = cur.getString(5),
                        reconciliationStatus = cur.getString(6),
                        ledgerOpening = cur.getDouble(7),
                        ledgerDebits = cur.getDouble(8),
                        ledgerCredits = cur.getDouble(9),
                        ledgerClosing = cur.getDouble(10),
                        openBillOutstanding = cur.getDouble(11),
                        unallocatedAdvances = cur.getDouble(12),
                        unallocatedCredits = cur.getDouble(13),
                        reconciliationDiff = cur.getDouble(14),
                        verifiedOverdue = if (cur.isNull(15)) null else cur.getDouble(15),
                        financialRiskBand = cur.getString(16),
                        bucketNotDue = cur.getDouble(17),
                        bucketCurrent = cur.getDouble(18),
                        bucket1To30 = cur.getDouble(19),
                        bucket31To60 = cur.getDouble(20),
                        bucket61To90 = cur.getDouble(21),
                        bucket90Plus = cur.getDouble(22),
                        openBills = bills,
                        adjustments = adjsByAcc[acU] ?: emptyList(),
                        lastPayment = parseLastTxn(lpObj),
                        lastOrder = parseLastTxn(loObj),
                        totalOpenBills = cur.getInt(25)
                    )
                )
            }
        }

        val followups = mutableListOf<FollowupItem>()
        db.rawQuery(
            """SELECT followup_id, visit_id, customer_code, customer_name, followup_date, priority,
                      assigned_to, status, notes
               FROM cached_followups ORDER BY followup_date ASC, followup_id DESC""",
            null
        ).use { cur ->
            while (cur.moveToNext()) {
                followups.add(
                    FollowupItem(
                        followupId = cur.getInt(0),
                        visitId = cur.getInt(1),
                        customerCode = cur.getString(2),
                        customerName = cur.getString(3),
                        followupDate = cur.getString(4),
                        priority = cur.getString(5),
                        assignedTo = cur.getString(6),
                        status = cur.getString(7),
                        notes = cur.getString(8)
                    )
                )
            }
        }

        val comms = mutableListOf<CommitmentItem>()
        db.rawQuery(
            """SELECT commitment_id, account_code, account_name, promised_date, promised_amount,
                      status, assigned_rep, notes
               FROM cached_commitments ORDER BY promised_date ASC""",
            null
        ).use { cur ->
            while (cur.moveToNext()) {
                comms.add(
                    CommitmentItem(
                        commitmentId = cur.getInt(0),
                        accountCode = cur.getString(1),
                        accountName = cur.getString(2),
                        promisedDate = cur.getString(3),
                        promisedAmount = cur.getDouble(4),
                        status = cur.getString(5),
                        assignedRep = cur.getString(6),
                        notes = cur.getString(7)
                    )
                )
            }
        }

        val expiry = mutableListOf<ExpiryBatchItem>()
        db.rawQuery(
            """SELECT product_code, product_name, batch_number, expiry_date, days_to_expiry,
                      expiry_bucket, quantity, unit
               FROM cached_expiry ORDER BY id ASC""",
            null
        ).use { cur ->
            while (cur.moveToNext()) {
                expiry.add(
                    ExpiryBatchItem(
                        productCode = cur.getString(0),
                        productName = cur.getString(1),
                        batchNumber = cur.getString(2),
                        expiryDate = cur.getString(3),
                        daysToExpiry = if (cur.isNull(4)) null else cur.getInt(4),
                        expiryBucket = cur.getString(5),
                        quantity = cur.getDouble(6),
                        unit = cur.getString(7)
                    )
                )
            }
        }

        val actions = mutableListOf<AssignedActionItem>()
        db.rawQuery(
            """SELECT action_id, customer_code, customer_name, action_category, suggested_action,
                      priority, status, assigned_to, due_date, notes
               FROM cached_actions ORDER BY action_id DESC""",
            null
        ).use { cur ->
            while (cur.moveToNext()) {
                actions.add(
                    AssignedActionItem(
                        actionId = cur.getInt(0),
                        customerCode = cur.getString(1),
                        customerName = cur.getString(2),
                        actionCategory = cur.getString(3),
                        suggestedAction = cur.getString(4),
                        priority = cur.getString(5),
                        status = cur.getString(6),
                        assignedTo = cur.getString(7),
                        dueDate = cur.getString(8),
                        notes = cur.getString(9)
                    )
                )
            }
        }

        val visArr = try { JSONArray(visRaw) } catch (_: Exception) { JSONArray() }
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

        val scArr = try { JSONArray(scRaw) } catch (_: Exception) { JSONArray() }
        val scRows = ArrayList<String>(scArr.length())
        for (i in 0 until scArr.length()) {
            val o = scArr.getJSONObject(i)
            val rep = o.optString("salesman_code")
            val ach = if (o.isNull("target_achievement_pct")) "N/A" else "${o.optDouble("target_achievement_pct")}%"
            val net = formatInr(o.optDouble("net_sales", 0.0))
            val visCnt = o.optInt("visits_logged", 0)
            scRows.add("$rep\nTarget Achievement: $ach  |  Net Sales: $net\nLogged Visits: $visCnt")
        }

        val impArr = try { JSONArray(impRaw) } catch (_: Exception) { JSONArray() }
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

        val stOptsArr = try { JSONArray(pOptsRaw) } catch (_: Exception) { JSONArray() }
        val stOpts = if (stOptsArr.length() > 0) {
            (0 until stOptsArr.length()).map { stOptsArr.getString(it) }
        } else {
            listOf("Pending", "In Progress", "Contacted", "Order Received", "Payment Promised", "Completed", "Deferred")
        }

        val csOptsArr = try { JSONArray(cOptsRaw) } catch (_: Exception) { JSONArray() }
        val csOpts = if (csOptsArr.length() > 0) {
            (0 until csOptsArr.length()).map { csOptsArr.getString(it) }
        } else {
            listOf("Open", "Fulfilled", "Broken", "Rescheduled", "Cancelled")
        }

        val schedArr = try { JSONArray(schedRaw) } catch (_: Exception) { JSONArray() }
        val scheduledVisits = ArrayList<ScheduledVisitItem>(schedArr.length())
        for (i in 0 until schedArr.length()) {
            val o = schedArr.getJSONObject(i)
            scheduledVisits.add(
                ScheduledVisitItem(
                    visitId = o.optInt("visit_id"),
                    visitDate = o.optString("visit_date"),
                    representative = o.optString("representative"),
                    customerCode = o.optString("customer_code"),
                    customerName = o.optString("customer_name"),
                    territory = o.optString("territory"),
                    priority = o.optString("priority", "Medium"),
                    purpose = o.optString("purpose"),
                    status = o.optString("status"),
                    outcome = o.optString("outcome"),
                    orderValue = o.optDouble("order_value", 0.0),
                    nextFollowup = o.optString("next_followup"),
                    notes = o.optString("notes"),
                    scheduleSource = o.optString("schedule_source", "Manual")
                )
            )
        }

        val tkArr = try { JSONArray(ticketRaw) } catch (_: Exception) { JSONArray() }
        val visitTickets = ArrayList<VisitTicketItem>(tkArr.length())
        for (i in 0 until tkArr.length()) {
            val o = tkArr.getJSONObject(i)
            visitTickets.add(
                VisitTicketItem(
                    ticketId = o.optInt("ticket_id"),
                    customerCode = o.optString("customer_code"),
                    customerName = o.optString("customer_name"),
                    associateName = o.optString("associate_name"),
                    territory = o.optString("territory"),
                    scheduledDate = o.optString("scheduled_date"),
                    gapDays = o.optInt("gap_days", 0),
                    status = o.optString("status"),
                    visitOutcome = o.optString("visit_outcome", "Pending"),
                    orderValue = o.optDouble("order_value", 0.0),
                    notes = o.optString("notes"),
                    visitId = if (o.isNull("visit_id")) null else o.optInt("visit_id"),
                    nextTicketId = if (o.isNull("next_ticket_id")) null else o.optInt("next_ticket_id")
                )
            )
        }

        val tplArr = try { JSONArray(tplRaw) } catch (_: Exception) { JSONArray() }
        val messageTemplates = ArrayList<MessageTemplateItem>(tplArr.length())
        for (i in 0 until tplArr.length()) {
            val o = tplArr.getJSONObject(i)
            messageTemplates.add(
                MessageTemplateItem(
                    templateId = o.optInt("template_id"),
                    name = o.optString("name"),
                    campaignType = o.optString("campaign_type"),
                    targetSegment = o.optString("target_segment", "ALL"),
                    messageBody = o.optString("message_body")
                )
            )
        }

        val catArr = try { JSONArray(catRaw) } catch (_: Exception) { JSONArray() }
        val catalogItems = ArrayList<CatalogSkuItem>(catArr.length())
        for (i in 0 until catArr.length()) {
            val o = catArr.getJSONObject(i)
            catalogItems.add(
                CatalogSkuItem(
                    productCode = o.optString("product_code"),
                    productName = o.optString("product_name"),
                    packing = o.optString("packing"),
                    unit = o.optString("unit"),
                    gcode = o.optString("gcode"),
                    ratePtr = o.optDouble("rate_ptr", 0.0),
                    mrp = o.optDouble("mrp", 0.0),
                    dealQty = o.optDouble("deal_qty", 0.0),
                    freeQty = o.optDouble("free_qty", 0.0),
                    halfScheme = o.optInt("half_scheme", 0),
                    balanceQty = o.optDouble("balance_qty", 0.0),
                    nearExpiryFlag = o.optString("near_expiry_flag", ""),
                    recommendedDiscountPct = o.optDouble("recommended_discount_pct", 0.0),
                    clearanceRule = o.optString("clearance_rule", "")
                )
            )
        }

        val recentActArr = try { JSONArray(actRaw) } catch (_: Exception) { JSONArray() }
        val recentAct = ArrayList<SimpleRowItem>(recentActArr.length())
        for (i in 0 until recentActArr.length()) {
            val o = recentActArr.getJSONObject(i)
            recentAct.add(
                SimpleRowItem(
                    id = o.optString("id"),
                    title = o.optString("title"),
                    subtitle = o.optString("subtitle")
                )
            )
        }

        val assocObj = try { JSONObject(assocRaw) } catch (_: Exception) { JSONObject() }
        val tvItemsArr = assocObj.optJSONArray("today_visit_items") ?: JSONArray()
        val tvItems = ArrayList<TodayVisitSummaryItem>(tvItemsArr.length())
        for (i in 0 until tvItemsArr.length()) {
            val o = tvItemsArr.getJSONObject(i)
            tvItems.add(
                TodayVisitSummaryItem(
                    kind = o.optString("kind"),
                    id = o.optInt("id"),
                    customerCode = o.optString("customer_code"),
                    customerName = o.optString("customer_name"),
                    scheduledDate = o.optString("scheduled_date"),
                    status = o.optString("status")
                )
            )
        }
        val msObj = assocObj.optJSONObject("milestones") ?: JSONObject()
        val msSummary = MilestoneSummary(
            scopeMode = msObj.optString("scope_mode", "Associate"),
            monthLabel = msObj.optString("month_label", ""),
            monthlyTarget = if (msObj.isNull("monthly_target")) null else msObj.optDouble("monthly_target"),
            monthlyAchieved = msObj.optDouble("monthly_achieved", 0.0),
            monthlyPct = if (msObj.isNull("monthly_pct")) null else msObj.optDouble("monthly_pct"),
            quarterLabel = msObj.optString("quarter_label", ""),
            quarterlyTarget = if (msObj.isNull("quarterly_target")) null else msObj.optDouble("quarterly_target"),
            quarterlyAchieved = msObj.optDouble("quarterly_achieved", 0.0),
            quarterlyPct = if (msObj.isNull("quarterly_pct")) null else msObj.optDouble("quarterly_pct"),
            fyLabel = msObj.optString("fy_label", "FY2627"),
            fyTarget = if (msObj.isNull("fy_target")) null else msObj.optDouble("fy_target"),
            fyAchieved = msObj.optDouble("fy_achieved", 0.0),
            fyPct = if (msObj.isNull("fy_pct")) null else msObj.optDouble("fy_pct")
        )
        val assocSummary = if (assocObj.length() > 0) {
            AssociateSummary(
                associateName = assocObj.optString("associate_name"),
                todayDate = assocObj.optString("today_date"),
                todayTicketsDue = assocObj.optInt("today_tickets_due", 0),
                todayOverdueTickets = assocObj.optInt("today_overdue_tickets", 0),
                todayScheduledDue = assocObj.optInt("today_scheduled_due", 0),
                todayAssignedTotal = assocObj.optInt("today_assigned_total", 0),
                todayCompleted = assocObj.optInt("today_completed", 0),
                visitsCompletedTillToday = assocObj.optInt("visits_completed_till_today", 0),
                visitsDueNotCompleted = assocObj.optInt("visits_due_not_completed", 0),
                productiveVisitsCount = assocObj.optInt("productive_visits_count", 0),
                visitSuccessPct = assocObj.optDouble("visit_success_pct", 0.0),
                todayVisitItems = tvItems,
                salesTargetAssigned = if (assocObj.isNull("sales_target_assigned")) null else assocObj.optDouble("sales_target_assigned"),
                salesTargetAchieved = assocObj.optDouble("sales_target_achieved", 0.0),
                targetAchievementPct = if (assocObj.isNull("target_achievement_pct")) null else assocObj.optDouble("target_achievement_pct"),
                visitTargetAssigned = if (assocObj.isNull("visit_target_assigned")) null else assocObj.optInt("visit_target_assigned"),
                visitsAchieved = assocObj.optInt("visits_achieved", 0),
                milestones = msSummary
            )
        } else null

        val fmArr = try { JSONArray(fmRaw) } catch (_: Exception) { JSONArray() }
        val fmItems = ArrayList<FastMovingItem>(fmArr.length())
        for (i in 0 until fmArr.length()) {
            val o = fmArr.getJSONObject(i)
            fmItems.add(
                FastMovingItem(
                    productCode = o.optString("product_code"),
                    productName = o.optString("product_name"),
                    unit = o.optString("unit"),
                    salesDays90d = o.optInt("sales_days_90d", 0),
                    salesQty90d = o.optDouble("sales_qty_90d", 0.0),
                    closingQty = o.optDouble("closing_qty", 0.0),
                    stockCoverageDays = if (o.isNull("stock_coverage_days")) null else o.optDouble("stock_coverage_days"),
                    stockAlertSeverity = o.optString("stock_alert_severity", "Normal")
                )
            )
        }

        val mrObj = try { JSONObject(mrRaw) } catch (_: Exception) { JSONObject() }
        val mrPack = if (mrObj.length() > 0 && mrObj.has("summary")) {
            val sObj = mrObj.optJSONObject("summary") ?: JSONObject()
            val compArr = mrObj.optJSONArray("assigned_companies") ?: JSONArray()
            val comps = ArrayList<String>(compArr.length())
            for (i in 0 until compArr.length()) {
                val c = compArr.optString(i).trim()
                if (c.isNotEmpty()) comps.add(c)
            }
            val trArr = mrObj.optJSONArray("assigned_traits") ?: JSONArray()
            val traitsList = ArrayList<String>(trArr.length())
            for (i in 0 until trArr.length()) {
                val t = trArr.optString(i).trim()
                if (t.isNotEmpty()) traitsList.add(t)
            }
            val tArr = mrObj.optJSONArray("traceability") ?: JSONArray()
            val traces = ArrayList<MrTraceItem>(tArr.length())
            for (i in 0 until tArr.length()) {
                val o = tArr.getJSONObject(i)
                traces.add(
                    MrTraceItem(
                        txDate = o.optString("tx_date"),
                        movementType = o.optString("movement_type"),
                        company = o.optString("company"),
                        productCode = o.optString("product_code"),
                        productName = o.optString("product_name"),
                        batchNumber = o.optString("batch_number"),
                        qtyIn = o.optDouble("qty_in", 0.0),
                        qtyOut = o.optDouble("qty_out", 0.0),
                        value = o.optDouble("value", 0.0),
                        supplierName = o.optString("supplier_name"),
                        customerName = o.optString("customer_name")
                    )
                )
            }
            val cArr = mrObj.optJSONArray("customer_forecasts") ?: JSONArray()
            val custFcs = ArrayList<MrCustomerForecastItem>(cArr.length())
            for (i in 0 until cArr.length()) {
                val o = cArr.getJSONObject(i)
                custFcs.add(
                    MrCustomerForecastItem(
                        customerCode = o.optString("customer_code"),
                        customerName = o.optString("customer_name"),
                        city = o.optString("city"),
                        area = o.optString("area"),
                        daysSinceLastOrder = o.optInt("days_since_last_order", 0),
                        activeMonths = o.optInt("active_months", 0),
                        totalActualSales = o.optDouble("total_actual_sales", 0.0),
                        avgMonthlyWorth = o.optDouble("avg_monthly_worth", 0.0),
                        projectedYearlyWorth = o.optDouble("projected_yearly_worth", 0.0),
                        recent3mAvg = o.optDouble("recent_3m_avg", 0.0),
                        trendPct = o.optDouble("trend_pct", 0.0),
                        customerPersona = o.optString("customer_persona"),
                        investmentPriority = o.optString("investment_priority"),
                        suggestedScheme = o.optString("suggested_scheme"),
                        eligibleSchemeSkus = o.optString("eligible_scheme_skus")
                    )
                )
            }
            val dArr = mrObj.optJSONArray("demand_forecasts") ?: JSONArray()
            val demands = ArrayList<MrDemandItem>(dArr.length())
            for (i in 0 until dArr.length()) {
                val o = dArr.getJSONObject(i)
                demands.add(
                    MrDemandItem(
                        company = o.optString("company"),
                        productCode = o.optString("product_code"),
                        productName = o.optString("product_name"),
                        unit = o.optString("unit"),
                        avgMonthlyPurchaseQty = o.optDouble("avg_monthly_purchase_qty", 0.0),
                        avgMonthlySaleQty = o.optDouble("avg_monthly_sale_qty", 0.0),
                        predictedNextMonthDemand = o.optDouble("predicted_next_month_demand", 0.0),
                        currentClosingStock = o.optDouble("current_closing_stock", 0.0),
                        stockCoverageMonths = if (o.isNull("stock_coverage_months")) null else o.optDouble("stock_coverage_months"),
                        recommendedStockistOrderQty = o.optDouble("recommended_stockist_order_qty", 0.0),
                        stockistAction = o.optString("stockist_action")
                    )
                )
            }
            val pArr = mrObj.optJSONArray("item_profitability") ?: JSONArray()
            val profs = ArrayList<MrProfitItem>(pArr.length())
            for (i in 0 until pArr.length()) {
                val o = pArr.getJSONObject(i)
                profs.add(
                    MrProfitItem(
                        company = o.optString("company"),
                        productCode = o.optString("product_code"),
                        productName = o.optString("product_name"),
                        unit = o.optString("unit"),
                        netPurchaseQty = o.optDouble("net_purchase_qty", 0.0),
                        netSaleQty = o.optDouble("net_sale_qty", 0.0),
                        purchaseValue = o.optDouble("purchase_value", 0.0),
                        cogsValue = o.optDouble("cogs_value", 0.0),
                        actualSaleValue = o.optDouble("actual_sale_value", 0.0),
                        grossProfit = o.optDouble("gross_profit", 0.0),
                        profitPct = if (o.isNull("profit_pct")) null else o.optDouble("profit_pct")
                    )
                )
            }
            val slArr = mrObj.optJSONArray("sales_ledger") ?: JSONArray()
            val salesLedgerList = ArrayList<MrSaleLedgerItem>(slArr.length())
            for (i in 0 until slArr.length()) {
                val o = slArr.getJSONObject(i)
                salesLedgerList.add(
                    MrSaleLedgerItem(
                        txDate = o.optString("tx_date"),
                        month = o.optString("month"),
                        company = o.optString("company"),
                        productCode = o.optString("product_code"),
                        productName = o.optString("product_name"),
                        customerCode = o.optString("customer_code"),
                        customerName = o.optString("customer_name"),
                        qty = o.optDouble("qty", 0.0),
                        value = o.optDouble("value", 0.0)
                    )
                )
            }
            val msArr = mrObj.optJSONArray("monthly_status") ?: JSONArray()
            val monthlyList = ArrayList<MrMonthlyStatusItem>(msArr.length())
            for (i in 0 until msArr.length()) {
                val o = msArr.getJSONObject(i)
                monthlyList.add(
                    MrMonthlyStatusItem(
                        month = o.optString("month"),
                        purchaseQty = o.optDouble("purchase_qty", 0.0),
                        purchaseValue = o.optDouble("purchase_value", 0.0),
                        saleQty = o.optDouble("sale_qty", 0.0),
                        actualSaleValue = o.optDouble("actual_sale_value", 0.0),
                        cogsValue = o.optDouble("cogs_value", 0.0),
                        grossProfit = o.optDouble("gross_profit", 0.0),
                        profitPct = o.optDouble("profit_pct", 0.0),
                        activeSkus = o.optInt("active_skus", 0),
                        activeCustomers = o.optInt("active_customers", 0)
                    )
                )
            }
            MrPack(
                assignedCompanies = comps,
                assignedTraits = traitsList,
                summary = MrSummary(
                    totalPurchaseValue = sObj.optDouble("total_purchase_value", 0.0),
                    totalActualSale = sObj.optDouble("total_actual_sale", 0.0),
                    totalCogs = sObj.optDouble("total_cogs", 0.0),
                    totalGrossProfit = sObj.optDouble("total_gross_profit", 0.0),
                    profitPct = sObj.optDouble("profit_pct", 0.0),
                    skuCount = sObj.optInt("sku_count", 0),
                    customerCount = sObj.optInt("customer_count", 0),
                    movementCount = sObj.optInt("movement_count", 0),
                    urgentRestockCount = sObj.optInt("urgent_restock_count", 0)
                ),
                traceability = traces,
                salesLedger = salesLedgerList,
                monthlyStatus = monthlyList,
                customerForecasts = custFcs,
                demandForecasts = demands,
                itemProfitability = profs
            )
        } else null

        val photosObj = try { JSONObject(photosRaw) } catch (_: Exception) { JSONObject() }
        val photoMap = LinkedHashMap<String, String>(photosObj.length())
        val pKeys = photosObj.keys()
        while (pKeys.hasNext()) {
            val k = pKeys.next().trim().uppercase()
            if (k.isNotEmpty()) {
                photoMap[k] = photosObj.optString(k, "")
            }
        }

        return BootstrapPack(
            syncedAt = syncedAt,
            snapshotKey = snapKey,
            cutoffDate = cutoff,
            customers = customers,
            openFollowups = followups,
            openCommitments = comms,
            recentVisits = visits,
            scorecardRows = scRows,
            expiryBatches = expiry,
            partyLedgers = ledgers,
            impersonatableUsers = impUsers,
            assignedActions = actions,
            scheduledVisits = scheduledVisits,
            visitTickets = visitTickets,
            messageTemplates = messageTemplates,
            catalog = catalogItems,
            recentActivity = recentAct,
            fastMovingItems = fmItems,
            associateSummary = assocSummary,
            mrPack = mrPack,
            productPhotos = photoMap,
            partyStatusOptions = stOpts,
            commitmentStatusOptions = csOpts
        )
    }

    fun enqueueOutbox(item: OutboxItem) {
        val cv = ContentValues().apply {
            put("client_uuid", item.clientUuid)
            put("entity_type", item.entityType)
            put("payload_json", item.payloadJson)
            put("queued_at", item.queuedAt)
            put("last_error", item.lastError)
        }
        writableDatabase.insertWithOnConflict("sync_outbox", null, cv, SQLiteDatabase.CONFLICT_REPLACE)
    }

    fun getOutbox(): List<OutboxItem> {
        val out = mutableListOf<OutboxItem>()
        readableDatabase.rawQuery(
            "SELECT client_uuid, entity_type, payload_json, queued_at, last_error FROM sync_outbox ORDER BY queued_at ASC",
            null
        ).use { cur ->
            while (cur.moveToNext()) {
                out.add(
                    OutboxItem(
                        clientUuid = cur.getString(0),
                        entityType = cur.getString(1),
                        payloadJson = cur.getString(2),
                        queuedAt = cur.getString(3),
                        lastError = cur.getString(4) ?: ""
                    )
                )
            }
        }
        return out
    }

    fun updateOutboxErrors(errors: Map<String, String>) {
        if (errors.isEmpty()) return
        val db = writableDatabase
        db.beginTransaction()
        try {
            for ((cid, err) in errors) {
                val cv = ContentValues().apply { put("last_error", err) }
                db.update("sync_outbox", cv, "client_uuid = ?", arrayOf(cid))
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    fun deleteOutboxId(clientUuid: String) {
        writableDatabase.delete("sync_outbox", "client_uuid = ?", arrayOf(clientUuid))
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
        writableDatabase.delete("cached_followups", "followup_id = ?", arrayOf(followupId.toString()))
    }

    fun updateChemistStatusLocally(customerCode: String, status: String, notes: String) {
        val cv = ContentValues().apply {
            put("assignment_status", status)
            put("assignment_notes", notes)
        }
        writableDatabase.update("cached_customers", cv, "UPPER(code) = UPPER(?)", arrayOf(customerCode))
    }

    fun markActionCompletedLocally(actionId: Int) {
        writableDatabase.delete("cached_actions", "action_id = ?", arrayOf(actionId.toString()))
    }

    fun updateFollowupLocally(followupId: Int, status: String, followupDate: String?, notes: String?) {
        if (status == "Completed" || status == "Cancelled") {
            markFollowupRemovedLocally(followupId)
            return
        }
        val cv = ContentValues().apply {
            put("status", status)
            if (!followupDate.isNullOrBlank()) put("followup_date", followupDate)
            if (!notes.isNullOrBlank()) put("notes", notes)
        }
        writableDatabase.update("cached_followups", cv, "followup_id = ?", arrayOf(followupId.toString()))
    }

    fun markCommitmentUpdatedLocally(commitmentId: Int, status: String) {
        if (status == "Open") return
        writableDatabase.delete("cached_commitments", "commitment_id = ?", arrayOf(commitmentId.toString()))
    }

    fun updateScheduledVisitLocally(
        visitId: Int,
        status: String,
        outcome: String,
        orderValue: Double,
        notes: String
    ) {
        val raw = readableDatabase.rawQuery(
            "SELECT scheduled_visits_json FROM pack_meta WHERE id = 1",
            null
        ).use { cur -> if (cur.moveToFirst()) cur.getString(0) ?: "[]" else "[]" }
        val arr = try { JSONArray(raw) } catch (_: Exception) { JSONArray() }
        val out = JSONArray()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            if (o.optInt("visit_id") == visitId) {
                if (status != "Completed" && status != "Cancelled") {
                    o.put("status", status)
                    o.put("outcome", outcome)
                    o.put("order_value", orderValue)
                    o.put("notes", notes)
                    out.put(o)
                }
            } else {
                out.put(o)
            }
        }
        val cv = ContentValues().apply { put("scheduled_visits_json", out.toString()) }
        writableDatabase.update("pack_meta", cv, "id = 1", null)
    }

    fun updateVisitTicketLocally(
        ticketId: Int,
        status: String,
        visitOutcome: String,
        orderValue: Double,
        notes: String
    ) {
        val raw = readableDatabase.rawQuery(
            "SELECT visit_tickets_json FROM pack_meta WHERE id = 1",
            null
        ).use { cur -> if (cur.moveToFirst()) cur.getString(0) ?: "[]" else "[]" }
        val arr = try { JSONArray(raw) } catch (_: Exception) { JSONArray() }
        val out = JSONArray()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            if (o.optInt("ticket_id") == ticketId) {
                if (status != "Completed" && status != "Missed" && status != "Cancelled") {
                    o.put("status", status)
                    o.put("visit_outcome", visitOutcome)
                    o.put("order_value", orderValue)
                    o.put("notes", notes)
                    out.put(o)
                }
            } else {
                out.put(o)
            }
        }
        val cv = ContentValues().apply { put("visit_tickets_json", out.toString()) }
        writableDatabase.update("pack_meta", cv, "id = 1", null)
    }

    fun clearCacheTables(clearOutbox: Boolean = false) {
        val db = writableDatabase
        db.beginTransaction()
        try {
            val tables = mutableListOf(
                "pack_meta",
                "cached_customers",
                "cached_ledgers",
                "cached_bills",
                "cached_adjustments",
                "cached_expiry",
                "cached_followups",
                "cached_commitments",
                "cached_actions"
            )
            if (clearOutbox) {
                tables.add("sync_outbox")
            }
            for (t in tables) {
                db.delete(t, null, null)
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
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
    }
}
