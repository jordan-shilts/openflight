import { useEffect, useReducer, useState } from 'react';
import { createArmed, createSettle } from '../utils/armed';

function useRedrawn<T extends { cancel: () => void }>(create: (onChange: () => void) => T): T {
  const [, redraw] = useReducer((count: number) => count + 1, 0);
  const [value] = useState(() => create(redraw));
  useEffect(() => () => value.cancel(), [value]);
  return value;
}

/** A button that asks first; see `createArmed`. */
export const useArmed = () => useRedrawn(createArmed);

/** Buttons that change place; see `createSettle`. Call `start` in the press that moves them. */
export const useSettle = () => useRedrawn(createSettle);
