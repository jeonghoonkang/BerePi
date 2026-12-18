# Quantization

## 알고리즘 종류 (대표적인 3개를 간단한 것부터 복잡한 것까지 순서로)
- RTN (Round-To-Nearest)
- AWQ (Activation-aware Weight Quantization)
- GPTQ (Generative Pre-trained Transformer Quantization)

## Scheme (Format)
- W8A16
- W4A16
- W8A8
- W4A8
- W는 Weights, A는 Activations, 숫자는 몇 bit로 줄일지
- 참고로 보통 LLM은 W16A16으로 구성되어있음
- 줄일 수 없는 layer (header layer, normalization layer 등)도 있기에, W8A8이 사용되어도 50%까지 줄어들지는 않음

## 추천
- GPTQ + W4A16
