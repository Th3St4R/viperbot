import unittest
import test_store


class CatalogBanner(unittest.TestCase):
    setUp = test_store.Tests.setUp
    act = test_store.Tests.act

    def test_owner_product_image_and_remove(self):
        self.act(2, "banner:p:1")
        self.act(2, photo="bad")
        self.assertEqual(self.s.setting("banner:p:1"), "")
        self.act(1, "banner:p:1")
        self.act(1, photo="my-photo")
        jobs = self.act(2, "p:1")
        self.assertEqual(jobs[0][0], "sendPhoto")
        self.assertEqual(jobs[0][1]["photo"], "my-photo")
        self.assertEqual(jobs[1][0], "sendMessage")
        self.act(2, "bannerdel:p:1")
        self.assertEqual(self.s.setting("banner:p:1"), "my-photo")
        self.act(1, "bannerdel:p:1")
        self.assertEqual(self.act(2, "p:1")[0][0], "sendMessage")

    def test_nested_category_image(self):
        cid = self.s.category_id("AI")
        self.act(1, "banner:c:" + str(cid))
        self.act(1, photo="category-photo")
        jobs = self.act(2, "browse:1:1:0")
        self.assertEqual(jobs[0][1]["photo"], "category-photo")
        self.assertEqual(jobs[1][0], "sendMessage")
        self.assertEqual(self.act(2, "shop")[0][0], "sendMessage")
