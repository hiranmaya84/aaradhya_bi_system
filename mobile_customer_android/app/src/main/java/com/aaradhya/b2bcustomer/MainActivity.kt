package com.aaradhya.b2bcustomer

import android.content.Intent
import android.graphics.Paint
import android.graphics.pdf.PdfDocument
import android.net.Uri
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Inventory2
import androidx.compose.material.icons.filled.Medication
import androidx.compose.material.icons.filled.ReceiptLong
import androidx.compose.material.icons.filled.ShoppingCart
import androidx.compose.material3.Icon
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import com.aaradhya.b2bcustomer.data.CustomerPrefs
import com.aaradhya.b2bcustomer.model.CatalogProduct
import com.aaradhya.b2bcustomer.model.CustomerKpis
import com.aaradhya.b2bcustomer.model.CustomerLedgerSummary
import com.aaradhya.b2bcustomer.model.CustomerOrder
import com.aaradhya.b2bcustomer.model.CustomerProfile
import com.aaradhya.b2bcustomer.model.CustomerTab
import com.aaradhya.b2bcustomer.model.DemoData
import com.aaradhya.b2bcustomer.model.OpenBill
import com.aaradhya.b2bcustomer.model.OrderStep
import com.aaradhya.b2bcustomer.model.formatInr
import com.aaradhya.b2bcustomer.network.CustomerApiClient
import com.aaradhya.b2bcustomer.ui.screens.CartScreen
import com.aaradhya.b2bcustomer.ui.screens.CatalogScreen
import com.aaradhya.b2bcustomer.ui.screens.HomeScreen
import com.aaradhya.b2bcustomer.ui.screens.LedgerScreen
import com.aaradhya.b2bcustomer.ui.screens.LoginScreen
import com.aaradhya.b2bcustomer.ui.screens.OrdersScreen
import com.aaradhya.b2bcustomer.ui.screens.ThemeSettingsSheet
import com.aaradhya.b2bcustomer.ui.theme.AaradhyaCustomerTheme
import com.aaradhya.b2bcustomer.ui.theme.LocalBrandColors
import kotlinx.coroutines.launch
import java.io.File
import java.io.FileOutputStream

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = CustomerPrefs(this)
        setContent {
            AaradhyaCustomerApp(prefs = prefs)
        }
    }
}

@Composable
private fun AaradhyaCustomerApp(prefs: CustomerPrefs) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    var themeVariant by remember { mutableStateOf(prefs.themeVariant) }
    var darkMode by remember { mutableStateOf(prefs.darkMode) }
    var isDemoMode by remember { mutableStateOf(prefs.isDemoMode) }
    var token by remember { mutableStateOf(prefs.token) }
    var customer by remember { mutableStateOf(if (prefs.isDemoMode) DemoData.customer else prefs.loadCustomer()) }

    var loginLoading by remember { mutableStateOf(false) }
    var loginError by remember { mutableStateOf<String?>(null) }

    var currentTab by remember { mutableStateOf(CustomerTab.HOME) }
    var showSettings by remember { mutableStateOf(false) }

    var kpis by remember { mutableStateOf(CustomerKpis()) }
    var hotScheme by remember { mutableStateOf<CatalogProduct?>(null) }
    var frequentlyOrdered by remember { mutableStateOf<List<CatalogProduct>>(emptyList()) }
    var catalogProducts by remember { mutableStateOf<List<CatalogProduct>>(emptyList()) }
    var orders by remember { mutableStateOf<List<CustomerOrder>>(emptyList()) }
    var ledger by remember { mutableStateOf(CustomerLedgerSummary()) }

    var searchQuery by remember { mutableStateOf("") }
    var selectedCategory by remember { mutableStateOf("All") }
    var deliveryMode by remember { mutableStateOf("Express") }
    var isPlacingOrder by remember { mutableStateOf(false) }
    var hasUnreadOrder by remember { mutableStateOf(false) }

    val cart = remember { mutableStateMapOf<String, Int>() }
    val knownProducts = remember { mutableStateMapOf<String, CatalogProduct>() }

    fun showToast(msg: String) {
        Toast.makeText(context, msg, Toast.LENGTH_SHORT).show()
    }

    fun loadDemoData() {
        customer = DemoData.customer
        isDemoMode = true
        prefs.isDemoMode = true
        catalogProducts = DemoData.products
        DemoData.products.forEach { knownProducts[it.productCode] = it }
        frequentlyOrdered = DemoData.products.take(2)
        hotScheme = DemoData.products.firstOrNull { it.schemeLabel.isNotBlank() }
        orders = DemoData.orders
        ledger = DemoData.ledger
        kpis = CustomerKpis(
            outstanding = DemoData.ledger.totalPayable,
            overdue = DemoData.ledger.overdueAmount,
            activeOrders = DemoData.orders.size,
            creditLimit = DemoData.customer.creditLimit
        )
        cart.clear()
        cart["p1"] = 10
        cart["p4"] = 10
        cart["p2"] = 5
    }

    suspend fun refreshFromServer(activeToken: String) {
        val baseUrl = prefs.serverUrl
        runCatching {
            val dash = CustomerApiClient.fetchDashboard(baseUrl, activeToken)
            kpis = dash.kpis
            hotScheme = dash.hotScheme
            frequentlyOrdered = dash.frequentlyOrdered
            dash.frequentlyOrdered.forEach { knownProducts[it.productCode] = it }
        }
        runCatching {
            val cat = CustomerApiClient.fetchCatalog(baseUrl, activeToken)
            catalogProducts = cat
            cat.forEach { knownProducts[it.productCode] = it }
        }
        runCatching {
            orders = CustomerApiClient.fetchOrders(baseUrl, activeToken)
        }
        runCatching {
            ledger = CustomerApiClient.fetchLedger(baseUrl, activeToken)
        }
    }

    LaunchedEffect(customer?.customerCode, isDemoMode) {
        if (isDemoMode) {
            loadDemoData()
        } else if (customer != null && token.isNotBlank()) {
            refreshFromServer(token)
        }
    }

    AaradhyaCustomerTheme(variant = themeVariant, darkTheme = darkMode) {
        val bc = LocalBrandColors.current

        if (customer == null) {
            LoginScreen(
                initialServerUrl = prefs.serverUrl,
                isLoading = loginLoading,
                errorMessage = loginError,
                onLogin = { srv, ident, pin ->
                    prefs.serverUrl = srv
                    loginLoading = true
                    loginError = null
                    scope.launch {
                        runCatching {
                            CustomerApiClient.login(srv, ident, pin)
                        }.onSuccess { res ->
                            token = res.token
                            prefs.token = res.token
                            prefs.isDemoMode = false
                            isDemoMode = false
                            prefs.saveCustomer(res.customer)
                            customer = res.customer
                            loginLoading = false
                        }.onFailure { err ->
                            loginError = err.message ?: "Login failed"
                            loginLoading = false
                        }
                    }
                },
                onDemoMode = {
                    loadDemoData()
                }
            )
        } else {
            val cartItems = cart.entries.mapNotNull { (code, qty) ->
                if (qty <= 0) null else knownProducts[code]?.let { it to qty }
            }
            val cartUnits = cartItems.size
            val cartGrandTotal = cartItems.sumOf { (p, q) ->
                val line = p.ptr * q
                line + line * (p.gstPct / 100.0)
            }

            fun updateCart(product: CatalogProduct, delta: Int) {
                knownProducts[product.productCode] = product
                val next = ((cart[product.productCode] ?: 0) + delta).coerceAtLeast(0)
                if (next == 0) cart.remove(product.productCode) else cart[product.productCode] = next
            }

            Scaffold(
                containerColor = bc.canvas,
                bottomBar = {
                    BottomNavBar(
                        currentTab = currentTab,
                        cartCount = cartUnits,
                        hasUnreadOrder = hasUnreadOrder,
                        onSelect = { tab ->
                            currentTab = tab
                            if (tab == CustomerTab.ORDERS) hasUnreadOrder = false
                        }
                    )
                }
            ) { innerPadding ->
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(bottom = innerPadding.calculateBottomPadding())
                ) {
                    when (currentTab) {
                        CustomerTab.HOME -> HomeScreen(
                            customer = customer!!,
                            kpis = kpis,
                            hotScheme = hotScheme,
                            frequentlyOrdered = frequentlyOrdered,
                            cart = cart,
                            onNavigate = { currentTab = it },
                            onAddToCart = { prod, delta ->
                                updateCart(prod, delta)
                                showToast("${prod.productName} added to cart")
                            },
                            onOpenSettings = { showSettings = true },
                            onShowToast = ::showToast
                        )

                        CustomerTab.CATALOG -> CatalogScreen(
                            products = catalogProducts,
                            searchQuery = searchQuery,
                            selectedCategory = selectedCategory,
                            cart = cart,
                            onSearchChange = { searchQuery = it },
                            onCategoryChange = { selectedCategory = it },
                            onUpdateCart = ::updateCart
                        )

                        CustomerTab.CART -> CartScreen(
                            cartItems = cartItems,
                            deliveryMode = deliveryMode,
                            isPlacingOrder = isPlacingOrder,
                            onDeliveryModeChange = { deliveryMode = it },
                            onUpdateCart = ::updateCart,
                            onPlaceOrder = {
                                if (cartItems.isEmpty()) return@CartScreen
                                if (isDemoMode) {
                                    val newId = "ORD-${(8850..8999).random()}"
                                    val newOrder = CustomerOrder(
                                        id = newId,
                                        date = "Just now",
                                        itemsCount = cartItems.size,
                                        amount = cartGrandTotal,
                                        status = "Pending",
                                        payment = "Credit",
                                        delivery = deliveryMode,
                                        steps = listOf(
                                            OrderStep("Order Placed", "Just now", true),
                                            OrderStep("Packed at Padampur Hub", "Pending", false),
                                            OrderStep("Dispatched", "Pending", false),
                                            OrderStep("Delivered", if (deliveryMode == "Express") "Est. 4 hrs" else "Est. Tomorrow", false)
                                        )
                                    )
                                    orders = listOf(newOrder) + orders
                                    cart.clear()
                                    hasUnreadOrder = true
                                    currentTab = CustomerTab.ORDERS
                                    showToast("Order $newId placed successfully!")
                                } else {
                                    isPlacingOrder = true
                                    scope.launch {
                                        runCatching {
                                            CustomerApiClient.placeOrder(
                                                baseUrl = prefs.serverUrl,
                                                token = token,
                                                deliveryMode = deliveryMode,
                                                paymentMode = "Credit",
                                                items = cartItems
                                            )
                                        }.onSuccess { placed ->
                                            orders = listOf(placed) + orders
                                            cart.clear()
                                            isPlacingOrder = false
                                            hasUnreadOrder = true
                                            currentTab = CustomerTab.ORDERS
                                            showToast("Order ${placed.id} placed!")
                                        }.onFailure { err ->
                                            isPlacingOrder = false
                                            showToast(err.message ?: "Failed to place order")
                                        }
                                    }
                                }
                            }
                        )

                        CustomerTab.ORDERS -> OrdersScreen(
                            orders = orders,
                            onReorder = { _ ->
                                val first = catalogProducts.firstOrNull()
                                if (first != null) {
                                    updateCart(first, 5)
                                    showToast("Added ${first.productName} to cart")
                                }
                            }
                        )

                        CustomerTab.LEDGER -> LedgerScreen(
                            ledger = ledger,
                            onDownloadPdf = { bill ->
                                shareBillPdf(context, customer!!, bill)
                            },
                            onPayNow = { bill ->
                                val uri = Uri.parse(
                                    "upi://pay?pa=aaradhyapharma@upi&pn=Aaradhya%20Pharmaceuticals&am=${bill.amount}&cu=INR&tn=${bill.id}"
                                )
                                val intent = Intent(Intent.ACTION_VIEW, uri)
                                runCatching { context.startActivity(intent) }
                                    .onFailure { showToast("No UPI app installed. Bill: ${bill.id} (${formatInr(bill.amount)})") }
                            }
                        )
                    }

                    // Floating Cart Bar on Home & Catalog
                    if (cartUnits > 0 && (currentTab == CustomerTab.HOME || currentTab == CustomerTab.CATALOG)) {
                        Surface(
                            modifier = Modifier
                                .align(Alignment.BottomCenter)
                                .padding(horizontal = 12.dp, vertical = 10.dp)
                                .fillMaxWidth()
                                .clickable { currentTab = CustomerTab.CART },
                            shape = RoundedCornerShape(16.dp),
                            color = bc.primaryDark,
                            shadowElevation = 8.dp
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 14.dp, vertical = 11.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(10.dp)
                                ) {
                                    Box(
                                        modifier = Modifier
                                            .size(32.dp)
                                            .clip(RoundedCornerShape(10.dp))
                                            .background(bc.accent),
                                        contentAlignment = Alignment.Center
                                    ) {
                                        Text("$cartUnits", color = Color.White, fontWeight = FontWeight.ExtraBold, fontSize = 13.sp)
                                    }
                                    Column {
                                        Text("Est. Total (incl. GST)", color = Color.White.copy(alpha = 0.78f), fontSize = 10.sp)
                                        Text(formatInr(cartGrandTotal), color = Color.White, fontWeight = FontWeight.ExtraBold, fontSize = 14.sp)
                                    }
                                }
                                Surface(
                                    shape = RoundedCornerShape(10.dp),
                                    color = Color.White.copy(alpha = 0.12f)
                                ) {
                                    Row(
                                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                                        verticalAlignment = Alignment.CenterVertically
                                    ) {
                                        Text("Checkout", color = bc.accent, fontWeight = FontWeight.Bold, fontSize = 12.sp)
                                        Icon(Icons.Default.ChevronRight, contentDescription = null, tint = bc.accent, modifier = Modifier.size(16.dp))
                                    }
                                }
                            }
                        }
                    }
                }
            }

            if (showSettings) {
                ThemeSettingsSheet(
                    customer = customer!!,
                    currentVariant = themeVariant,
                    darkMode = darkMode,
                    isDemoMode = isDemoMode,
                    onSelectVariant = {
                        themeVariant = it
                        prefs.themeVariant = it
                    },
                    onToggleDarkMode = {
                        darkMode = it
                        prefs.darkMode = it
                    },
                    onSignOut = {
                        showSettings = false
                        prefs.clearSession()
                        token = ""
                        isDemoMode = false
                        customer = null
                        cart.clear()
                    },
                    onDismiss = { showSettings = false }
                )
            }
        }
    }
}

@Composable
private fun BottomNavBar(
    currentTab: CustomerTab,
    cartCount: Int,
    hasUnreadOrder: Boolean,
    onSelect: (CustomerTab) -> Unit
) {
    val bc = LocalBrandColors.current
    val items: List<Pair<CustomerTab, ImageVector>> = listOf(
        CustomerTab.HOME to Icons.Default.Home,
        CustomerTab.CATALOG to Icons.Default.Medication,
        CustomerTab.CART to Icons.Default.ShoppingCart,
        CustomerTab.ORDERS to Icons.Default.Inventory2,
        CustomerTab.LEDGER to Icons.Default.ReceiptLong
    )

    Surface(
        color = bc.card,
        shadowElevation = 8.dp
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 6.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.SpaceAround,
            verticalAlignment = Alignment.CenterVertically
        ) {
            items.forEach { (tab, icon) ->
                val active = tab == currentTab
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(12.dp))
                        .background(if (active) bc.primaryLight else Color.Transparent)
                        .clickable { onSelect(tab) }
                        .padding(horizontal = 12.dp, vertical = 6.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Box {
                            Icon(
                                icon,
                                contentDescription = tab.label,
                                tint = if (active) bc.primary else bc.textMuted,
                                modifier = Modifier.size(20.dp)
                            )
                            if (tab == CustomerTab.CART && cartCount > 0) {
                                Box(
                                    modifier = Modifier
                                        .align(Alignment.TopEnd)
                                        .clip(CircleShape)
                                        .background(bc.accent)
                                        .padding(horizontal = 4.dp),
                                    contentAlignment = Alignment.Center
                                ) {
                                    Text("$cartCount", color = Color.White, fontSize = 8.sp, fontWeight = FontWeight.Bold)
                                }
                            }
                            if (tab == CustomerTab.ORDERS && hasUnreadOrder) {
                                Box(
                                    modifier = Modifier
                                        .align(Alignment.TopEnd)
                                        .size(7.dp)
                                        .clip(CircleShape)
                                        .background(bc.accent)
                                )
                            }
                        }
                        Text(
                            tab.label,
                            fontSize = 10.sp,
                            fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                            color = if (active) bc.primary else bc.textMuted
                        )
                    }
                }
            }
        }
    }
}

private fun shareBillPdf(context: android.content.Context, customer: CustomerProfile, bill: OpenBill) {
    runCatching {
        val doc = PdfDocument()
        val pageInfo = PdfDocument.PageInfo.Builder(595, 842, 1).create()
        val page = doc.startPage(pageInfo)
        val canvas = page.canvas
        val titlePaint = Paint().apply {
            textSize = 18f
            isFakeBoldText = true
            color = android.graphics.Color.rgb(0, 82, 74)
        }
        val bodyPaint = Paint().apply {
            textSize = 12f
            color = android.graphics.Color.BLACK
        }
        canvas.drawText("Aaradhya Pharmaceuticals — Padampur, Odisha", 40f, 60f, titlePaint)
        canvas.drawText("Customer: ${customer.customerName} (${customer.customerCode})", 40f, 100f, bodyPaint)
        canvas.drawText("Invoice No: ${bill.id}", 40f, 130f, bodyPaint)
        canvas.drawText("Bill Date: ${bill.date}", 40f, 155f, bodyPaint)
        canvas.drawText("Due Date: ${bill.due}", 40f, 180f, bodyPaint)
        canvas.drawText("Status: ${bill.status}", 40f, 205f, bodyPaint)
        canvas.drawText("Pending Amount: ${formatInr(bill.amount)}", 40f, 235f, titlePaint)
        doc.finishPage(page)

        val outFile = File(context.cacheDir, "${bill.id}.pdf")
        FileOutputStream(outFile).use { doc.writeTo(it) }
        doc.close()

        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", outFile)
        val shareIntent = Intent(Intent.ACTION_SEND).apply {
            type = "application/pdf"
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        context.startActivity(Intent.createChooser(shareIntent, "Share Invoice ${bill.id}"))
    }.onFailure {
        Toast.makeText(context, "Unable to export PDF: ${it.message}", Toast.LENGTH_SHORT).show()
    }
}
