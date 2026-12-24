#include <Arduino.h>

// Arduino IDE may generate updateButton()'s prototype before the struct body.
struct Button;

// Buttons use INPUT_PULLUP, so a pressed button reads LOW.
const uint8_t PIN_DISCORD = 7;
const uint8_t PIN_SPOTIFY = 6;
const uint8_t PIN_MIXER = 5;
const uint8_t PIN_ENCODER_A = 2;  // INT0
const uint8_t PIN_ENCODER_B = 3;

const unsigned long DEBOUNCE_MS = 40;
const unsigned long LONG_PRESS_MS = 450;
const unsigned long ENCODER_BOUNCE_US = 3000;

volatile int16_t encoderSteps = 0;
volatile unsigned long lastEncoderEdgeUs = 0;

void encoderFallingEdge() {
  const unsigned long now = micros();
  if (now - lastEncoderEdgeUs < ENCODER_BOUNCE_US) return;
  lastEncoderEdgeUs = now;

  // On the falling edge A is LOW. Swap these labels to reverse direction.
  if (digitalRead(PIN_ENCODER_B) == HIGH) {
    ++encoderSteps;  // Clockwise
  } else {
    --encoderSteps;  // Counter-clockwise
  }
}

struct Button {
  uint8_t pin;
  bool rawPressed;
  bool stablePressed;
  unsigned long rawChangedAt;
  unsigned long pressedAt;
  bool longSent;
};

Button discordButton = {PIN_DISCORD, false, false, 0, 0, false};
Button spotifyButton = {PIN_SPOTIFY, false, false, 0, 0, false};
Button mixerButton = {PIN_MIXER, false, false, 0, 0, false};

void emit(const __FlashStringHelper *eventName) {
  Serial.println(eventName);
}

void updateButton(Button &button, unsigned long now, const __FlashStringHelper *shortEvent,
                  const __FlashStringHelper *longEvent, bool longPressEnabled) {
  const bool pressed = (digitalRead(button.pin) == LOW);
  if (pressed != button.rawPressed) {
    button.rawPressed = pressed;
    button.rawChangedAt = now;
  }

  if (button.rawPressed != button.stablePressed &&
      now - button.rawChangedAt >= DEBOUNCE_MS) {
    button.stablePressed = button.rawPressed;
    if (button.stablePressed) {
      button.pressedAt = now;
      button.longSent = false;
      if (!longPressEnabled) emit(shortEvent);  // Mixer click fires on press.
    } else if (longPressEnabled && !button.longSent) {
      emit(shortEvent);
    }
  }

  if (longPressEnabled && button.stablePressed && !button.longSent &&
      now - button.pressedAt >= LONG_PRESS_MS) {
    button.longSent = true;
    emit(longEvent);
  }
}

void setup() {
  pinMode(PIN_DISCORD, INPUT_PULLUP);
  pinMode(PIN_SPOTIFY, INPUT_PULLUP);
  pinMode(PIN_MIXER, INPUT_PULLUP);
  pinMode(PIN_ENCODER_A, INPUT_PULLUP);
  pinMode(PIN_ENCODER_B, INPUT_PULLUP);

  const unsigned long now = millis();
  Button *buttons[] = {&discordButton, &spotifyButton, &mixerButton};
  for (uint8_t i = 0; i < 3; ++i) {
    buttons[i]->rawPressed = (digitalRead(buttons[i]->pin) == LOW);
    buttons[i]->stablePressed = buttons[i]->rawPressed;
    buttons[i]->rawChangedAt = now;
  }

  Serial.begin(115200);
  attachInterrupt(digitalPinToInterrupt(PIN_ENCODER_A), encoderFallingEdge, FALLING);
}

void loop() {
  const unsigned long now = millis();
  updateButton(discordButton, now, F("DISCORD_SHORT"), F("DISCORD_LONG"), true);
  updateButton(spotifyButton, now, F("SPOTIFY_SHORT"), F("SPOTIFY_LONG"), true);
  updateButton(mixerButton, now, F("MIXER_CLICK"), F(""), false);

  int16_t steps;
  noInterrupts();
  steps = encoderSteps;
  encoderSteps = 0;
  interrupts();

  while (steps > 0) {
    emit(F("ENC_CW"));
    --steps;
  }
  while (steps < 0) {
    emit(F("ENC_CCW"));
    ++steps;
  }
}
