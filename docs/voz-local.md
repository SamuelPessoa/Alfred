# Voz local do Atlas

Verificado em 26/11/2026. O que é medição, o que é plano e o que falta confirmar está indicado.

## Decisões

- Voz: Kokoro-82M, `pm_alex`, velocidade 0,9, `lang_code="p"`, sem clonagem.
- LLM: Ollama 0.34.0, `alfred:latest` (4,2B, Q4_K_M).
- Agora: modo de voz aberto **por botão** na interface web, no PC, sem palavra de ativação. Envia após
  2 s de silêncio, volta a escutar depois da resposta e pausa após 15 s sem fala.
- Depois: Home Assistant em máquina sempre ligada e um satélite de voz no quarto.

## Fase 1: botão no PC (implementada)

    navegador (:8765) --/api/transcribe, /api/voz--> serviço de voz (127.0.0.1:8766) --> Ollama (127.0.0.1:11434)
                                    faster-whisper (CPU), Kokoro (GPU, cai para CPU)

| Serviço | Porta | Ambiente | Como subir |
| --- | --- | --- | --- |
| Interface do Atlas | 8765 | `.venv` | `./scripts/run_web.sh` |
| Voz | 8766, só loopback | `.venv-voz` (Python 3.11) | sobe junto com a interface |
| Ollama | 11434, só loopback | sistema | já é serviço |

O modelo não recebe ferramentas na voz: conversa, mas não executa nada. A conversa de voz
aparece no chat e é salva na conversa (o agente de texto não a recebe
quando a conversa já tem um checkpoint próprio). O microfone do navegador exige
`http://localhost:8765` ou HTTPS; pelo IP da rede em HTTP não funciona.

### Medições (Ryzen 5 4600G + RTX 4060)

| Item | Resultado |
| --- | --- |
| Kokoro, ~7 s de fala, CPU | 2,0 s (velocidade 1,0) / 2,2 s (0,9), mediana de 5 |
| Kokoro, mesma frase, GPU | 0,10 s / 0,11 s |
| faster-whisper `small` int8, CPU, ~7 s de áudio | 2,2 a 2,4 s |
| VRAM total em uso: antes / com LLM (32k) / + Kokoro | 1797 / 5296 / 6251 MB |
| Turno completo por `/api/voz` | 2,3 a 3,6 s (2 turnos) |

Ressalvas: o áudio de teste é sintético (Kokoro), então a precisão real do Whisper deve ser
medida com a sua voz; o nome "Alfred" saiu como "Alfreds" no teste. O modelo `medium`
(download de ~1,5 GB, estimativa) não foi testado.

## Fase 2: casa (plano, nada comprado)

| Máquina | Roda | Observação |
| --- | --- | --- |
| Mini PC x86 sempre ligado | Home Assistant OS, Assist, Whisper, TTS, coordenador Zigbee | controle local |
| PC com RTX 4060 | Ollama | só conversa livre |
| Satélite no quarto | microfone, alto-falante, microWakeWord | candidato: Voice PE |

**Mini PC em vez de Raspberry Pi:** a documentação do HA cita ~8 s por comando com Whisper
num Pi 4 e menos de 1 s num Intel NUC
([fonte](https://www.home-assistant.io/voice_control/voice_remote_local_assistant/)).
O Speech-to-Phrase, que seria rápido no Pi, lista só português de Portugal
([fonte](https://github.com/OHF-Voice/speech-to-phrase)).

**Portas:** Home Assistant 8123; Ollama 11434 (aberta só para o HA); Whisper e Piper via
Wyoming ficam internos ao HA OS.

**TTS com o PC desligado:** precisa rodar no mini PC. O Piper é a opção oficial e tem vozes
pt-BR ([Wyoming](https://www.home-assistant.io/integrations/wyoming/)). Não há suporte
oficial a Kokoro no HA; seria uma ponte de terceiros, ainda não avaliada, e sem CUDA.

### Satélite: Home Assistant Voice PE

- Palavra de ativação no aparelho é **microWakeWord**, não openWakeWord; prontas:
  "Okay Nabu", "Hey Jarvis", "Hey Mycroft"
  ([fonte](https://www.home-assistant.io/voice-pe/)). openWakeWord roda no servidor
  ([fonte](https://www.home-assistant.io/voice_control/about_wake_word/)).
  "Alfred" exigiria treinar um modelo e gravar firmware próprio.
- A página oficial declara firmware aberto (ESP32 e XMOS) e uso sem Home Assistant Cloud.
  [Código ESPHome](https://github.com/esphome/home-assistant-voice-pe),
  [esquemático](https://support.nabucasa.com/hc/en-us/articles/26195183130525-Home-Assistant-Voice-Preview-Edition-Circuit-diagram-schematic).
- **Falta antes de comprar:** conferir a licença do firmware e o código-fonte do XMOS.

### Home Assistant: configuração

1. Copiar `integrations/homeassistant/custom_sentences/pt-BR/` para a pasta de config e juntar
   `configuration-voz.yaml` ao `configuration.yaml`, trocando as entidades. Formato:
   [frases](https://www.home-assistant.io/voice_control/custom_sentences_yaml/),
   [intent_script](https://www.home-assistant.io/integrations/intent_script/). O nome de pasta
   `pt-BR` segue o código do idioma, mas **não foi testado num HA real**.
2. Integração [Ollama](https://www.home-assistant.io/integrations/ollama/) (pela interface):
   URL `http://IP_DO_PC:11434`, modelo `alfred:latest`, janela de contexto **32768** (o padrão
   8192 faria recarregar o modelo ao alternar com o Atlas), keep alive de 30 min (o padrão -1
   prende a VRAM), controle do Home Assistant **desligado**.
3. No assistente: idioma pt-BR, STT faster-whisper, agente Ollama e
   **"Prefer handling commands locally" ligado**
   ([fonte](https://www.home-assistant.io/voice_control/)).

**Pendente:** o que o HA responde com o PC desligado não está documentado. Se não for um aviso
claro, será preciso um agente de fallback. Testar.

### Expor o Ollama para o HA (não executado)

O Ollama não documenta autenticação ([FAQ](https://docs.ollama.com/faq)): quem alcança a porta
usa o modelo e a API. Restrinja ao IP do HA. Confira antes a zona do firewall, porque a zona
padrão de desktop do Fedora costuma liberar portas altas para toda a rede.

    sudo firewall-cmd --get-active-zones
    sudo firewall-cmd --permanent --add-rich-rule='rule family="ipv4" source not address="IP_DO_HA" port port="11434" protocol="tcp" reject'
    sudo firewall-cmd --reload
    sudo systemctl edit ollama.service   # em [Service]: Environment="OLLAMA_HOST=0.0.0.0:11434"
    sudo systemctl daemon-reload && sudo systemctl restart ollama

## Tomadas (nada comprado)

Preferir **Zigbee**: funciona sem nuvem. Coordenador: Home Assistant Connect ZBT-2
(recomendado) ou Sonoff ZBDongle-E (testado)
([fonte](https://www.home-assistant.io/connectivity/zigbee/)).

| Candidata (padrão NBR 14136) | O que se sabe | Falta confirmar |
| --- | --- | --- |
| Zemismart ZMO-606 (10 A / 20 A) | [loja](https://inteligenciaemcasa.com.br/dispositivo/tomada-de-20a-zigbee-da-zemismart/) informa Zigbee2MQTT | Anatel, lista oficial do Zigbee2MQTT |
| Tuya TS011F versão BR | [fórum](https://homeassistantbrasil.com.br/t/plug-br-com-consumo-compativel-com-zigbee2mqtt/10461) relata uso | varia por fabricante e firmware; Anatel |

Nenhuma teve homologação Anatel nem compatibilidade confirmada em fonte oficial.

Antes de comprar: conferir o código exato em <https://www.zigbee2mqtt.io/supported-devices/>
(ou na lista do ZHA) e a homologação na Anatel.

- Abajur: tomada de 10 A. Use lâmpada comum, com o interruptor do abajur sempre ligado.
- Ventilador: só funciona por tomada se tiver chave mecânica que fica na posição ligada.
  Com controle eletrônico ou remoto, ele pode não religar. Ventilador de teto pede módulo
  relé instalado por eletricista.
- Luz do quarto: lâmpada Zigbee (interruptor da parede sempre ligado) ou módulo no interruptor.

## Checklist de validação

Fase 1 (botão):

- [x] Turno completo pela API responde com texto e áudio.
- [x] Ollama inacessível (simulado) responde "conversa livre indisponível" em voz.
- [x] Serviço de voz desligado mostra erro claro.
- [x] `/api/voz` sem token responde 401.
- [ ] Botão no navegador, com o seu microfone.
- [ ] Transcrição da sua voz, com ruído do quarto e ventilador ligado.

Fase 2 (casa):

- [ ] Com o PC desligado: ligar e desligar luz, abajur e ventilador por voz.
- [ ] Com o PC desligado: pergunta livre gera o aviso de indisponível.
- [ ] Com o PC ligado: conversa livre funciona e comandos continuam locais.
- [ ] Palavra de ativação dispara com a caixa tocando (testar em 3 volumes).
- [ ] Sem internet: comandos continuam funcionando.
