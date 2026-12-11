# Pironman 5 LED 제어

일반 Pironman 5의 RGB LED 4개를 흰색으로 3번 깜빡입니다.
전원 버튼 LED 대신 GPIO10(SPI0 MOSI)에 연결된 RGB LED를 사용합니다.
Pro Max/UPS 등 LED 구성이나 제어 방식이 다른 모델은 대상이 아닙니다.

## Raspberry Pi에서 실행

```bash
sudo apt install python3-spidev
sudo raspi-config # Interface Options → SPI → Enable
cd /home/tinyos/devel_opment/BerePi/apps/raspi/pironman5
sudo python3 control.py --blink
```

`/dev/spidev0.0`과 RGB 제어 점퍼의 연결이 필요합니다.
같은 SPI 버스를 사용하는 화면 등 다른 장치가 있으면 함께 사용하지 마세요.

실행 중인 `pironman5.service`는 잠시 중지한 뒤 정상 종료·오류·Ctrl+C·SIGTERM 시
다시 시작합니다. 그동안 공식 서비스의 팬 자동 제어와 OLED 갱신도 잠시 중지됩니다.
기존 설정 파일은 변경하지 않습니다. 서비스가 원래 꺼져 있었다면 LED를 끈 채 종료합니다.
SIGKILL이나 전원 차단으로 중단되면 `sudo systemctl start pironman5.service`로 복구하세요.

공식 참고 자료:
- https://github.com/sunfounder/pironman5/blob/v1/pironman5/variants/modules/ws2812.py
- https://docs.sunfounder.com/projects/pironman5/en/latest/pironman5/optional_modules/35_screen.html

하드웨어 없이 검증: `python3 -m unittest test_control.py`
