# Pasta do modelo

Coloque aqui os pesos do modelo (ex.: Qwen 3.5 7B–9B modificado), no formato
que o seu servidor de inferência espera:

- **Ollama**: um `Modelfile` apontando para o `.gguf`, mais o próprio `.gguf`.
- **vLLM / Transformers**: pasta no formato HuggingFace (`config.json`,
  `*.safetensors`, `tokenizer.json`, etc.).
- **llama.cpp server**: o `.gguf` direto.

O resto do Atlas nunca importa pesos diretamente — ele só fala com o
servidor de inferência via API OpenAI-compatible (`config.yaml -> model.api_base`).
Isso significa que trocar de modelo é:

1. Trocar o conteúdo desta pasta (ou apontar `model.path` para outro lugar).
2. Subir o servidor de inferência servindo o novo modelo com o mesmo `served_name`.
3. Reiniciar o Atlas. Nenhum código muda.

Os adapters LoRA gerados pelo loop de aprendizado (`atlas/learning/train_lora.py`)
ficam em `models/adapters/`, separados do modelo base, para nunca sobrescrevê-lo.
