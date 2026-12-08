import yaml


def test_model_name_matches_local_ollama_model():
    cfg = yaml.safe_load(open('config.yaml', 'r', encoding='utf-8'))
    assert cfg['model']['served_name'] == 'alfred:latest'
