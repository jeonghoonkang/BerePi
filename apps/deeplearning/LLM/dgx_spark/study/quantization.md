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

## Calibration Dataset
- compress할 때, 특별히 정확도의 감소를 최소화하고 싶은 대상이 있다면, 그 dataset을 기준으로 compress
- dataset으로 사용되지 않은 내용에 대해서는 정확도 감소폭이 더 클 수 있음
- 특별히 대상이 없으면, WikiText-2의 사용을 추천
