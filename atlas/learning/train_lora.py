"""
Loop de aprendizado: transforma as trajetórias registradas em exemplos de
treino e faz um fine-tune LoRA incremental do modelo base, salvando o
adapter em models/adapters/ — sem nunca tocar nos pesos base.

Uso:
    python -m atlas.learning.train_lora --config config.yaml

Requer GPU (RTX 4060 é suficiente para LoRA em 7B-9B com quantização 4-bit).
Rode isso de tempos em tempos (ex.: cron semanal, ou manualmente quando
`trajectories.jsonl` passar de `learning.min_trajectories_for_finetune`).
"""
from __future__ import annotations

import argparse
import json
import os
import time

import yaml
from datasets import Dataset
from peft import LoraConfig, get_peft_model
from transformers import (
    AutoModelForCausalLM,
    AutoTokenizer,
    BitsAndBytesConfig,
    Trainer,
    TrainingArguments,
)


def load_trajectories(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def trajectory_to_text(record: dict) -> str | None:
    """Converte uma trajetória bem-sucedida numa sequência de treino
    simples: tarefa -> sequência de ações -> resposta final. Trajetórias
    que não terminaram em sucesso são descartadas do treino supervisionado
    (mas continuam disponíveis pra análise/RAG)."""
    if record.get("outcome") != "success":
        return None

    lines = [f"### Tarefa\n{record['task']}\n"]
    for step in record["steps"]:
        if step["type"] == "tool_call":
            lines.append(f"### Ação\n{step['name']}({json.dumps(step['args'], ensure_ascii=False)})")
            lines.append(f"### Observação\n{json.dumps(step['result'], ensure_ascii=False)[:1000]}")
        elif step["type"] == "final":
            lines.append(f"### Resposta final\n{step['content']}")
    return "\n\n".join(lines)


def build_dataset(trajectories: list[dict], tokenizer, max_len: int = 2048) -> Dataset:
    texts = [t for t in (trajectory_to_text(r) for r in trajectories) if t]

    def tokenize(batch):
        return tokenizer(batch["text"], truncation=True, max_length=max_len, padding="max_length")

    ds = Dataset.from_dict({"text": texts})
    return ds.map(tokenize, batched=True, remove_columns=["text"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args()

    with open(args.config, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    lcfg = cfg["learning"]
    mcfg = cfg["model"]

    trajectories = load_trajectories(lcfg["trajectories_path"])
    n_success = sum(1 for t in trajectories if t.get("outcome") == "success")
    print(f"Trajetórias carregadas: {len(trajectories)} (sucesso: {n_success})")

    if n_success < lcfg["min_trajectories_for_finetune"]:
        print(
            f"Menos de {lcfg['min_trajectories_for_finetune']} trajetórias "
            "bem-sucedidas ainda — aguardando mais dados antes de treinar."
        )
        return

    tokenizer = AutoTokenizer.from_pretrained(mcfg["path"])
    tokenizer.pad_token = tokenizer.pad_token or tokenizer.eos_token

    bnb_config = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype="bfloat16")
    base_model = AutoModelForCausalLM.from_pretrained(
        mcfg["path"], quantization_config=bnb_config, device_map="auto"
    )

    lora_cfg = LoraConfig(
        r=lcfg["lora"]["r"],
        lora_alpha=lcfg["lora"]["alpha"],
        lora_dropout=lcfg["lora"]["dropout"],
        target_modules=lcfg["lora"]["target_modules"],
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(base_model, lora_cfg)
    model.print_trainable_parameters()

    dataset = build_dataset(trajectories, tokenizer)

    out_dir = os.path.join(mcfg["adapters_path"], time.strftime("%Y%m%d-%H%M%S"))
    training_args = TrainingArguments(
        output_dir=out_dir,
        num_train_epochs=lcfg["lora"]["epochs"],
        per_device_train_batch_size=1,
        gradient_accumulation_steps=8,
        learning_rate=lcfg["lora"]["learning_rate"],
        logging_steps=10,
        save_strategy="epoch",
        bf16=True,
    )

    trainer = Trainer(model=model, args=training_args, train_dataset=dataset)
    trainer.train()
    model.save_pretrained(out_dir)
    print(f"Adapter LoRA salvo em: {out_dir}")
    print("Aponte model.adapters_path / seu servidor de inferência pra esse adapter para usá-lo.")


if __name__ == "__main__":
    main()
