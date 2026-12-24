import { create } from 'zustand';

const STORAGE_KEY = 'openflight.speak-shots:v1';

function readStored(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) === 'on';
  } catch {
    return false;
  }
}

interface SpeechState {
  /** Off until switched on, and kept per screen: two talking at once cannot be understood. */
  speakShots: boolean;
  setSpeakShots: (speakShots: boolean) => void;
}

export const useSpeechStore = create<SpeechState>((set) => ({
  speakShots: readStored(),
  setSpeakShots: (speakShots) => {
    try {
      localStorage.setItem(STORAGE_KEY, speakShots ? 'on' : 'off');
    } catch {
      // Kept until the page is closed.
    }
    set({ speakShots });
  },
}));
