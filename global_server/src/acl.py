"""
Access Control List (ACL) Module for AgentLip Global Server.
Enforces security boundaries between public and secret ministry collections.
"""

from typing import List


class GlobalACL:
    @staticmethod
    def can_access(
        classification: str,
        owner_ministry: str,
        allowed_ministries: List[str],
        requester_ministry: str
    ) -> bool:
        """
        Проверяет, имеет ли запрашивающее ведомство право доступа к объекту.
        """
        if classification == "public":
            return True

        if owner_ministry == requester_ministry:
            return True

        if allowed_ministries and requester_ministry in allowed_ministries:
            return True

        return False
