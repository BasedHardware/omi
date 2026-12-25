from models.memories import CATEGORY_BOOSTS, Memory, MemoryCategory


def test_legacy_auto_category():
    assert CATEGORY_BOOSTS[MemoryCategory('auto').value] == 0
    assert Memory(content='legacy', category='auto').category == MemoryCategory.system
