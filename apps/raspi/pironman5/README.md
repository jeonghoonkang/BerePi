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

## 온도와 팬 권장 상태 확인

```bash
python3 control.py --check-temp
python3 control.py --check-temp --gpio-fan-mode 1
```

온도 확인은 sudo, SPI, spidev 없이 실행할 수 있습니다.
`/sys/class/thermal/thermal_zone0/temp`의 CPU 온도를 읽고 다음 기본 기준으로 판단합니다.

- CPU 팬: 50°C 미만 정지, 50°C 이상 30%, 60°C 이상 50%, 67.5°C 이상 70%, 75°C 이상 100%.
- 케이스 GPIO 팬 모드: 0 항상 가동, 1 Performance 50°C, 2 Cool 60°C,
  3 Balanced 67.5°C, 4 Quiet 70°C 이상 가동.

서비스 설정을 자동으로 읽지 않으므로 생략 시 Balanced(3) 가정임을 출력합니다.
실제 사용 중인 모드를 `--gpio-fan-mode`로 지정하세요. 이 옵션은 판단 기준만 바꿉니다.
출력은 온도 기준 권장 상태이며 실제 회전 상태나 사용자 팬 곡선·히스테리시스를 반영하지 않습니다.
팬 제어나 서비스 상태를 변경하지 않습니다.

기준: https://docs.sunfounder.com/projects/pironman5/en/latest/pironman5/faq.html
및 https://docs.sunfounder.com/projects/pironman5/en/latest/pironman5/control/control_with_commands.html
