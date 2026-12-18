from sqlalchemy.orm import Session

from backend.app.models.receipt import Category
from backend.app.repositories.category_repository import CategoryRepository


class CategoryService:
    """Предоставляет справочник категорий товаров."""

    def __init__(self, db_session: Session) -> None:
        """Создаёт репозиторий категорий для переданной сессии."""
        self.repository = CategoryRepository(db_session)

    def get_categories(self) -> list[Category]:
        """Возвращает категории из справочника в порядке названий."""
        return self.repository.get_categories()
