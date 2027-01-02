package com.aaradhya.b2bcustomer.model

import java.text.NumberFormat
import java.util.Locale

enum class CustomerTab(val label: String) {
    HOME("Home"),
    CATALOG("Catalog"),
    CART("Cart"),
    ORDERS("Orders"),
    LEDGER("Ledger")
}

data class CustomerProfile(
    val customerCode: String,
    val customerName: String,
    val area: String = "Padampur",
    val phone: String = "",
    val creditLimit: Double = 250000.0
)

data class CustomerKpis(
    val outstanding: Double = 0.0,
    val overdue: Double = 0.0,
    val activeOrders: Int = 0,
    val creditLimit: Double = 250000.0
)

data class CatalogProduct(
    val productCode: String,
    val productName: String,
    val company: String,
    val category: String,
    val composition: String,
    val packing: String,
    val mrp: Double,
    val ptr: Double,
    val gstPct: Double = 12.0,
    val stockStatus: String = "In Stock",
    val schemeBuy: Int = 0,
    val schemeFree: Int = 0,
    val schemeLabel: String = ""
) {
    fun calcFreeQty(qty: Int): Int {
        if (schemeBuy <= 0 || schemeFree <= 0 || qty < schemeBuy) return 0
        return (qty / schemeBuy) * schemeFree
    }
}

data class OrderStep(
    val label: String,
    val time: String,
    val done: Boolean
)

data class CustomerOrder(
    val id: String,
    val date: String,
    val itemsCount: Int,
    val amount: Double,
    val status: String,
    val payment: String = "Credit",
    val delivery: String = "Standard",
    val steps: List<OrderStep> = emptyList()
)

data class OpenBill(
    val id: String,
    val date: String,
    val due: String,
    val amount: Double,
    val status: String
)

data class CustomerLedgerSummary(
    val totalPayable: Double = 0.0,
    val overdueAmount: Double = 0.0,
    val bills: List<OpenBill> = emptyList()
)

fun formatInr(amount: Double): String {
    val fmt = NumberFormat.getNumberInstance(Locale("en", "IN")).apply {
        minimumFractionDigits = 2
        maximumFractionDigits = 2
    }
    return "₹" + fmt.format(amount)
}

object DemoData {
    val customer = CustomerProfile(
        customerCode = "DEMO-LC01",
        customerName = "LifeCare Chemist",
        area = "Padampur, Odisha",
        phone = "9876543210",
        creditLimit = 250000.0
    )

    val products = listOf(
        CatalogProduct(
            productCode = "p1",
            productName = "Calpol 650+ Tablet",
            company = "GSK Pharma",
            category = "Tablets",
            composition = "Paracetamol - 500 mg + Caffeine - 65 mg",
            packing = "15 Tabs / Strip",
            mrp = 38.50,
            ptr = 26.80,
            stockStatus = "In Stock",
            schemeBuy = 10,
            schemeFree = 2,
            schemeLabel = "10+2"
        ),
        CatalogProduct(
            productCode = "p2",
            productName = "Pan-D Capsule PR",
            company = "Alkem Labs",
            category = "Tablets",
            composition = "Pantoprazole - 40 mg + Domperidone - 30 mg",
            packing = "15 Caps / Strip",
            mrp = 199.00,
            ptr = 142.10,
            stockStatus = "In Stock",
            schemeBuy = 10,
            schemeFree = 1,
            schemeLabel = "10+1"
        ),
        CatalogProduct(
            productCode = "p3",
            productName = "Augmentin 625 Duo",
            company = "GSK Pharma",
            category = "Tablets",
            composition = "Amoxycillin - 500 mg + Clavulanic Acid - 125 mg",
            packing = "10 Tabs / Strip",
            mrp = 201.70,
            ptr = 148.50,
            stockStatus = "Low Stock"
        ),
        CatalogProduct(
            productCode = "p4",
            productName = "Ascoril LS Syrup",
            company = "Glenmark",
            category = "Syrups",
            composition = "Ambroxol - 30 mg + Levosalbutamol - 1 mg + Guaiphenesin - 50 mg",
            packing = "100 ml Bottle",
            mrp = 118.00,
            ptr = 84.50,
            stockStatus = "In Stock",
            schemeBuy = 10,
            schemeFree = 2,
            schemeLabel = "10+2"
        ),
        CatalogProduct(
            productCode = "p5",
            productName = "Shelcal 500 Tablet",
            company = "Torrent Pharma",
            category = "OTC",
            composition = "Calcium - 500 mg + Vitamin D3 - 250 IU",
            packing = "15 Tabs / Strip",
            mrp = 144.30,
            ptr = 103.00,
            stockStatus = "In Stock",
            schemeBuy = 10,
            schemeFree = 1,
            schemeLabel = "10+1"
        ),
        CatalogProduct(
            productCode = "p6",
            productName = "Monocef 1g Injection",
            company = "Aristo Pharma",
            category = "Injections",
            composition = "Ceftriaxone - 1000 mg",
            packing = "1 Vial + WFI",
            mrp = 68.40,
            ptr = 48.20,
            stockStatus = "In Stock",
            schemeBuy = 20,
            schemeFree = 3,
            schemeLabel = "20+3"
        )
    )

    val orders = listOf(
        CustomerOrder(
            id = "ORD-8841",
            date = "02 Jan 2027, 10:15 AM",
            itemsCount = 3,
            amount = 4280.50,
            status = "Dispatched",
            payment = "Credit",
            delivery = "Express",
            steps = listOf(
                OrderStep("Order Placed", "10:15 AM", true),
                OrderStep("Packed at Padampur Hub", "11:40 AM", true),
                OrderStep("Dispatched via Van #02", "02:10 PM", true),
                OrderStep("Delivered to Pharmacy", "Est. 5:30 PM", false)
            )
        ),
        CustomerOrder(
            id = "ORD-8812",
            date = "29 Dec 2026, 04:45 PM",
            itemsCount = 7,
            amount = 12450.00,
            status = "Delivered",
            payment = "Credit",
            delivery = "Standard",
            steps = listOf(
                OrderStep("Order Placed", "29 Dec", true),
                OrderStep("Packed at Padampur Hub", "29 Dec", true),
                OrderStep("Dispatched", "30 Dec", true),
                OrderStep("Delivered", "30 Dec, 11:20 AM", true)
            )
        )
    )

    val ledger = CustomerLedgerSummary(
        totalPayable = 55000.0,
        overdueAmount = 18450.0,
        bills = listOf(
            OpenBill("INV-AP-4091", "10 Dec 2026", "25 Dec 2026", 18450.0, "Overdue"),
            OpenBill("INV-AP-4155", "22 Dec 2026", "06 Jan 2027", 24100.0, "Pending"),
            OpenBill("INV-AP-4198", "29 Dec 2026", "13 Jan 2027", 12450.0, "Pending")
        )
    )
}
