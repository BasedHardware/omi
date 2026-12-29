package com.friend.ios.batch

import android.content.SharedPreferences
import org.junit.Assert.*
import org.junit.Test
import java.lang.reflect.Proxy
import java.util.Base64

class NativeAuthTokenRenewerTest {
    private val stored = mutableMapOf<String, Any>("flutter.uid" to "account-a")

    private val prefs = Proxy.newProxyInstance(SharedPreferences::class.java.classLoader,
        arrayOf(SharedPreferences::class.java)) { _, method, args ->
        when (method.name) {
            "getString" -> stored[args!![0]] as String? ?: args[1]
            "edit" -> editor()
            else -> error("Unexpected preference access: ${method.name}")
        }
    } as SharedPreferences

    private fun editor(): SharedPreferences.Editor {
        lateinit var self: SharedPreferences.Editor
        self = Proxy.newProxyInstance(SharedPreferences.Editor::class.java.classLoader,
            arrayOf(SharedPreferences.Editor::class.java)) { _, method, args ->
            when (method.name) {
                "putString" -> { stored[args!![0] as String] = args[1] as String; self }
                "apply" -> null
                else -> error("Unexpected editor access: ${method.name}")
            }
        } as SharedPreferences.Editor
        return self
    }

    private class Source(var account: String?) : IdTokenSource {
        val requests = mutableListOf<(String?) -> Unit>()
        override fun uid() = account
        override fun refresh(onToken: (String?) -> Unit) { requests.add(onToken) }
    }

    private fun renew(source: Source, uid: String = "account-a"): MutableList<String?> {
        val results = mutableListOf<String?>()
        NativeAuthTokenRenewer(prefs, source).renew(uid) { results.add(it) }
        return results
    }

    private fun jwt(sub: String?, expSeconds: Long = 2_000_000_000L): String {
        val claims = if (sub == null) """{"exp":$expSeconds}""" else """{"sub":"$sub","exp":$expSeconds}"""
        val payload = Base64.getUrlEncoder().withoutPadding().encodeToString(claims.toByteArray(Charsets.UTF_8))
        return "header.$payload.signature"
    }

    @Test fun `fresh token is stored where the streamer reads it and reported`() {
        val source = Source("account-a")
        val results = renew(source)
        assertTrue(results.isEmpty())
        val fresh = jwt("account-a")
        source.requests.single()(fresh)
        assertEquals(listOf<String?>(fresh), results)
        assertEquals(fresh, stored["flutter.nativeAuthToken"])
    }

    @Test fun `signed out or other account never asks for a token`() {
        for (account in listOf(null, "account-b")) {
            val source = Source(account)
            assertEquals(listOf<String?>(null), renew(source))
            assertTrue(source.requests.isEmpty())
        }
        assertFalse(stored.containsKey("flutter.nativeAuthToken"))
    }

    @Test fun `failed refresh and account changes in flight store nothing`() {
        val fresh = jwt("account-a")
        val changes = listOf<Pair<String?, (Source) -> Unit>>(
            null to { },
            "" to { },
            fresh to { it.account = null },
            fresh to { it.account = "account-b" },
            fresh to { stored["flutter.uid"] = "account-b" },
        )
        for ((token, change) in changes) {
            stored["flutter.uid"] = "account-a"
            val source = Source("account-a")
            val results = renew(source)
            change(source)
            source.requests.single()(token)
            assertEquals(listOf<String?>(null), results)
            assertFalse(stored.containsKey("flutter.nativeAuthToken"))
        }
    }

    @Test fun `mismatched jwt subject and opaque non-jwt tokens are rejected and not stored`() {
        val rejectedTokens = listOf(
            jwt("account-b"),
            jwt(null),
            "token-fresh",
            "not.a.jwt",
            "only-two.parts",
        )
        for (token in rejectedTokens) {
            stored["flutter.uid"] = "account-a"
            stored.remove("flutter.nativeAuthToken")
            val source = Source("account-a")
            val results = renew(source)
            source.requests.single()(token)
            assertEquals("Expected token '$token' to be rejected", listOf<String?>(null), results)
            assertFalse("Expected token '$token' not to be stored", stored.containsKey("flutter.nativeAuthToken"))
        }
    }
}
