import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]))
from app.auth import action_password_hash,verify_action_password

def test_action_password_hash_is_versioned_and_verified():
    encoded=action_password_hash('correct horse battery staple',b'0123456789abcdef')
    assert encoded.startswith('scrypt$v1$16384$8$1$')
    assert verify_action_password('correct horse battery staple',encoded)
    assert not verify_action_password('wrong password',encoded)

def test_action_password_rejects_legacy_or_malformed_encodings():
    assert not verify_action_password('secret','scrypt$0123456789abcdef$deadbeef')
    assert not verify_action_password('secret','scrypt$v2$999999$8$1$bad$bad')
    assert not verify_action_password('secret','not-an-encoding')
