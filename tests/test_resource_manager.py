import unittest

from resource_manager import (
    AllocationNotFound,
    InsufficientResources,
    ResourceManager,
)


class ResourceManagerTests(unittest.TestCase):
    def setUp(self):
        self.manager = ResourceManager()

    def test_configured_inventory_is_available(self):
        self.assertTrue(self.manager.check_availability("a100", 8))
        self.assertTrue(self.manager.check_availability("h100", 4))
        self.assertFalse(self.manager.check_availability("a100", 9))

    def test_allocation_reduces_availability_and_release_restores_it(self):
        allocation_id = self.manager.allocate_resources("a100", 3)

        self.assertFalse(self.manager.check_availability("a100", 6))
        self.assertTrue(self.manager.check_availability("a100", 5))

        self.manager.release_resources(allocation_id)
        self.assertTrue(self.manager.check_availability("a100", 8))

    def test_over_allocation_is_rejected(self):
        with self.assertRaises(InsufficientResources):
            self.manager.allocate_resources("h100", 5)

        self.assertTrue(self.manager.check_availability("h100", 4))

    def test_double_release_is_rejected(self):
        allocation_id = self.manager.allocate_resources("a100", 1)
        self.manager.release_resources(allocation_id)

        with self.assertRaises(AllocationNotFound):
            self.manager.release_resources(allocation_id)

    def test_invalid_requests_are_rejected(self):
        self.assertFalse(self.manager.check_availability("t4", 1))

        with self.assertRaises(ValueError):
            self.manager.allocate_resources("t4", 1)

        with self.assertRaises(ValueError):
            self.manager.allocate_resources("a100", 0)


if __name__ == "__main__":
    unittest.main()
