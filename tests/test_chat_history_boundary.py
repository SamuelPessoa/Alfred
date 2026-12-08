import datetime as dt
import json
from atlas.memory.db import Database
from atlas.memory.chat_store import ChatStore
from atlas.web.history import load_checkpoint


def test_same_numeric_id_in_other_database_gets_distinct_checkpoint(tmp_path):
    first = Database('sqlite:///' + str(tmp_path / 'first.db'))
    second = Database('sqlite:///' + str(tmp_path / 'second.db'))
    first.init(); second.init()
    a = ChatStore(first); b = ChatStore(second)
    assert a.create_conversation() == b.create_conversation() == 1
    assert a.checkpoint_identity(1)[0] != b.checkpoint_identity(1)[0]


def test_legacy_checkpoint_requires_visible_transcript_match(tmp_path):
    old = tmp_path / '1.json'
    old.write_text(json.dumps([{'role': 'user', 'content': 'Old chat task'},
                               {'role': 'assistant', 'content': 'Old reply'}]))
    created = dt.datetime.utcnow() - dt.timedelta(seconds=1)
    assert load_checkpoint(tmp_path, 'new-identity', 1, created, []) is None
    assert load_checkpoint(tmp_path, 'new-identity', 1, created,
                           [{'role': 'user', 'content': 'Different task'}]) is None
    assert load_checkpoint(tmp_path, 'original-identity', 1, created,
                           [{'role': 'user', 'content': 'Old chat task'},
                            {'role': 'assistant', 'content': 'Old reply'}]) is not None
