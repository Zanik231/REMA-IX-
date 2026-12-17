import unittest
from scripts.import_avito_firefox_cookies import convert


class AvitoCookieImportTests(unittest.TestCase):
    def row(self,host='.avito.ru',expiry=2000,attributes=''):
        return (host,'session','test-token','/',expiry,True,True,1,attributes)

    def test_only_avito_and_unpartitioned_cookies_are_exported(self):
        for host in ('example.com','.avito.ru.example.com','notavito.ru'):
            self.assertIsNone(convert(self.row(host=host),1000))
        self.assertIsNone(convert(self.row(attributes='^userContextId=1'),1000))
        self.assertEqual(convert(self.row(),1000)['value'],'test-token')

    def test_expired_cookies_are_ignored_and_lifetimes_never_extended(self):
        self.assertIsNone(convert(self.row(expiry=999),1000))
        self.assertEqual(convert(self.row(expiry=2000),1000)['expires'],2000)
        self.assertLess(convert(self.row(expiry=2**63-1),1000)['expires'],253402300799)
        self.assertEqual(convert(self.row(expiry=0),1000)['expires'],-1)

    def test_security_flags_survive_conversion(self):
        cookie=convert(self.row(),1000)
        self.assertTrue(cookie['secure'])
        self.assertTrue(cookie['httpOnly'])
        self.assertEqual(cookie['sameSite'],'Lax')
