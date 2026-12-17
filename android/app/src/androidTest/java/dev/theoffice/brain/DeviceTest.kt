package dev.theoffice.brain

import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProviderInfo
import android.content.Context
import android.content.pm.ApplicationInfo
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.junit.runner.RunWith
import java.security.GeneralSecurityException

/** What only a real Android can say. The device needs a screen lock (a PIN is enough). */
@RunWith(AndroidJUnit4::class)
class DeviceTest {
    private val app: Context = InstrumentationRegistry.getInstrumentation().targetContext
    private val prefs = app.getSharedPreferences("test", Context.MODE_PRIVATE)
    private val vault = Vault(prefs)

    @Test fun readingTokenIsEncrypted() {
        vault.put("token", "secret-é")
        assertEquals("secret-é", vault.get("token"))
        assertFalse(prefs.all.values.any { "secret" in it.toString() })
        vault.put("token", null)
        assertNull(vault.get("token"))
    }

    @Test fun answeringTokenIsClosedWithoutTheOwner() {
        val c = vault.lockNew()
        try {
            vault.keepAnswer(c, "secret")
            fail("the Keystore gave the key without a fingerprint or a PIN")
        } catch (e: GeneralSecurityException) {
            assertNull(prefs.getString("answer", null))
        }
    }

    @Test fun neverOnTheLockScreen() {
        val w = AppWidgetManager.getInstance(app).installedProviders.single { it.provider.packageName == app.packageName }
        assertEquals(AppWidgetProviderInfo.WIDGET_CATEGORY_HOME_SCREEN or AppWidgetProviderInfo.WIDGET_CATEGORY_NOT_KEYGUARD, w.widgetCategory)
    }

    @Test fun noBackup() = assertTrue(app.applicationInfo.flags and ApplicationInfo.FLAG_ALLOW_BACKUP == 0)
}
