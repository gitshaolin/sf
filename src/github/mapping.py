"""GitHub entity mapping for bidirectional sync."""

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional
from uuid import UUID


@dataclass
class EntityMapping:
    """Mapping between internal entity and GitHub artifact."""
    entity_type: str  # problem, solution, agent, loan
    entity_id: UUID
    github_type: str  # issue, pr, comment
    github_repo: str
    github_number: int
    github_url: Optional[str] = None
    created_at: datetime = None

    def __post_init__(self):
        if self.created_at is None:
            self.created_at = datetime.utcnow()


class GitHubMapper:
    """Manages mappings between internal entities and GitHub artifacts."""

    def __init__(self):
        self._by_entity: Dict[str, EntityMapping] = {}  # f"{type}:{id}" -> mapping
        self._by_github: Dict[str, EntityMapping] = {}  # f"{repo}:{number}" -> mapping

    async def create_mapping(
        self,
        entity_type: str,
        entity_id: UUID,
        github_type: str,
        github_repo: str,
        github_number: int,
        github_url: Optional[str] = None,
    ) -> EntityMapping:
        """Create a new mapping."""
        mapping = EntityMapping(
            entity_type=entity_type,
            entity_id=entity_id,
            github_type=github_type,
            github_repo=github_repo,
            github_number=github_number,
            github_url=github_url,
        )

        entity_key = f"{entity_type}:{entity_id}"
        github_key = f"{github_repo}:{github_number}"

        self._by_entity[entity_key] = mapping
        self._by_github[github_key] = mapping

        return mapping

    async def get_mapping_by_entity(
        self,
        entity_type: str,
        entity_id: UUID,
    ) -> Optional[EntityMapping]:
        """Get mapping by internal entity."""
        key = f"{entity_type}:{entity_id}"
        return self._by_entity.get(key)

    async def get_mapping_by_github(
        self,
        github_repo: str,
        github_number: int,
    ) -> Optional[EntityMapping]:
        """Get mapping by GitHub issue/PR number."""
        key = f"{github_repo}:{github_number}"
        return self._by_github.get(key)

    async def delete_mapping(
        self,
        entity_type: str,
        entity_id: UUID,
    ) -> bool:
        """Delete a mapping."""
        entity_key = f"{entity_type}:{entity_id}"
        mapping = self._by_entity.get(entity_key)

        if mapping is None:
            return False

        github_key = f"{mapping.github_repo}:{mapping.github_number}"

        del self._by_entity[entity_key]
        if github_key in self._by_github:
            del self._by_github[github_key]

        return True

    def get_all_mappings(
        self,
        entity_type: Optional[str] = None,
    ) -> List[EntityMapping]:
        """Get all mappings, optionally filtered by type."""
        mappings = list(self._by_entity.values())
        if entity_type:
            mappings = [m for m in mappings if m.entity_type == entity_type]
        return mappings

    def get_mappings_for_repo(self, repo: str) -> List[EntityMapping]:
        """Get all mappings for a specific repo."""
        return [
            m for m in self._by_entity.values()
            if m.github_repo == repo
        ]

    async def update_github_url(
        self,
        entity_type: str,
        entity_id: UUID,
        github_url: str,
    ) -> bool:
        """Update the GitHub URL for a mapping."""
        key = f"{entity_type}:{entity_id}"
        mapping = self._by_entity.get(key)

        if mapping is None:
            return False

        mapping.github_url = github_url
        return True

    def clear(self) -> None:
        """Clear all mappings."""
        self._by_entity.clear()
        self._by_github.clear()


class PersistentGitHubMapper(GitHubMapper):
    """GitHub mapper with database persistence."""

    def __init__(self, repository=None):
        super().__init__()
        self._repo = repository

    async def create_mapping(
        self,
        entity_type: str,
        entity_id: UUID,
        github_type: str,
        github_repo: str,
        github_number: int,
        github_url: Optional[str] = None,
    ) -> EntityMapping:
        """Create a new mapping and persist it."""
        # Create in-memory mapping
        mapping = await super().create_mapping(
            entity_type=entity_type,
            entity_id=entity_id,
            github_type=github_type,
            github_repo=github_repo,
            github_number=github_number,
            github_url=github_url,
        )

        # Persist to database if repository available
        if self._repo:
            await self._repo.create_github_mapping(
                entity_type=entity_type,
                entity_id=entity_id,
                github_type=github_type,
                github_repo=github_repo,
                github_number=github_number,
                github_url=github_url,
            )

        return mapping

    async def load_from_database(self) -> int:
        """Load all mappings from database."""
        if self._repo is None:
            return 0

        # This would load from GitHubMappingModel
        # For now, return 0 as we don't have the full implementation
        return 0

    async def get_mapping_by_entity(
        self,
        entity_type: str,
        entity_id: UUID,
    ) -> Optional[EntityMapping]:
        """Get mapping, checking database if not in memory."""
        # Check memory first
        mapping = await super().get_mapping_by_entity(entity_type, entity_id)
        if mapping:
            return mapping

        # Check database
        if self._repo:
            db_mapping = await self._repo.get_github_mapping_by_entity(
                entity_type, entity_id
            )
            if db_mapping:
                # Load into memory
                return await super().create_mapping(
                    entity_type=db_mapping.entity_type,
                    entity_id=db_mapping.entity_id,
                    github_type=db_mapping.github_type,
                    github_repo=db_mapping.github_repo,
                    github_number=db_mapping.github_number,
                    github_url=db_mapping.github_url,
                )

        return None

    async def get_mapping_by_github(
        self,
        github_repo: str,
        github_number: int,
    ) -> Optional[EntityMapping]:
        """Get mapping by GitHub reference, checking database."""
        # Check memory first
        mapping = await super().get_mapping_by_github(github_repo, github_number)
        if mapping:
            return mapping

        # Check database
        if self._repo:
            db_mapping = await self._repo.get_github_mapping_by_github(
                github_repo, github_number
            )
            if db_mapping:
                # Load into memory
                return await super().create_mapping(
                    entity_type=db_mapping.entity_type,
                    entity_id=db_mapping.entity_id,
                    github_type=db_mapping.github_type,
                    github_repo=db_mapping.github_repo,
                    github_number=db_mapping.github_number,
                    github_url=db_mapping.github_url,
                )

        return None
