package de.ithilfehansen.cockpit

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AddressTest {
    @Test fun httpNurImEigenenNetz() {
        for (h in listOf("192.168.1.5", "10.1.2.3", "172.16.0.1", "172.31.9.9", "100.64.0.1", "127.0.0.1", "srv", "srv.local", "nas.fritz.box", "[fd00::1]")) assertTrue(h, Address.isPrivate(h))
        for (h in listOf("172.32.0.1", "192.169.1.1", "8.8.8.8", "100.128.0.1", "cockpit.example.de", "10.evil.com", "10.0.0.1.evil.com", "[2001:db8::1]")) assertFalse(h, Address.isPrivate(h))
    }

    @Test fun eingabeWirdZuServer() {
        assertEquals(listOf("https://cockpit.example.de"), Address.candidates(" Cockpit.Example.de/app "))
        assertEquals(listOf("https://10.0.0.5:8095", "http://10.0.0.5:8095"), Address.candidates("10.0.0.5:8095"))
        assertEquals(listOf("http://10.0.0.5:8095"), Address.candidates("http://10.0.0.5:8095/hosts/3"))
        assertEquals(emptyList<String>(), Address.candidates("http://cockpit.example.de"))
        assertEquals(emptyList<String>(), Address.candidates("ftp://10.0.0.5"))
        assertEquals(emptyList<String>(), Address.candidates("  "))
    }

    @Test fun originOhneStandardport() {
        assertEquals("https://a.de", Address.origin("https://a.de:443/x?y"))
        assertEquals("https://a.de:8443", Address.origin("https://a.de:8443"))
        assertEquals("https://evil.de", Address.origin("https://a.de@evil.de/app"))
        assertNull(Address.origin("javascript:alert(1)"))
    }

    @Test fun pushZiele() {
        assertEquals("/app/hosts/12", Address.appPath("/hosts/12"))
        assertEquals("/app/tickets", Address.appPath("/tickets"))
        assertEquals("/app/feeds", Address.appPath("/rss?treffer=1"))
        assertEquals("/app", Address.appPath("/certificates/3"))
        assertEquals("/app", Address.appPath("//evil.de/app"))
        assertFalse(Address.isAppPath("/apps"))
    }
}
