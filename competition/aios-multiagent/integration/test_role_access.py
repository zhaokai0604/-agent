import unittest
from role_access import ROLE_ACTIONS, agent_role_from_id, role_action_allowed


class KernelRoleActionPolicy(unittest.TestCase):
    def test_roles_are_scoped_to_read_only_actions(self):
        self.assertEqual(ROLE_ACTIONS["disk"], {"disk"})
        self.assertTrue(role_action_allowed("log", "log"))
        self.assertTrue(role_action_allowed("log", "log_anomaly"))
        self.assertTrue(role_action_allowed("service", "service_fixture"))
        self.assertTrue(role_action_allowed("safety", "policy"))

    def test_cross_role_actions_are_denied(self):
        self.assertFalse(role_action_allowed("disk", "log"))
        self.assertFalse(role_action_allowed("safety", "service"))
        self.assertFalse(role_action_allowed("service", "disk"))
        self.assertFalse(role_action_allowed("unknown", "disk"))

    def test_identity_role_must_be_final_component(self):
        self.assertEqual(agent_role_from_id("t4_abc123_disk"), "disk")
        self.assertEqual(agent_role_from_id("t4_abc123_safety"), "safety")
        self.assertIsNone(agent_role_from_id("t4_abc123_admin"))
        self.assertIsNone(agent_role_from_id("bad name_disk"))


if __name__ == "__main__":
    unittest.main()
