'use client';
import { useEffect, useId } from 'react';
import {
  MotionValue,
  motion,
  useSpring,
  useTransform,
  motionValue,
} from 'motion/react';
import useMeasure from 'react-use-measure';

const TRANSITION = {
  type: 'spring' as const,
  stiffness: 320,
  damping: 32,
  mass: 0.5,
};

function Digit({ value, place }: { value: number; place: number }) {
  const valueRoundedToPlace = Math.floor(value / place) % 10;
  const initial = motionValue(valueRoundedToPlace);
  const animatedValue = useSpring(initial, TRANSITION);

  useEffect(() => {
    animatedValue.set(valueRoundedToPlace);
  }, [animatedValue, valueRoundedToPlace]);

  return (
    <div className='relative inline-block w-[1ch] overflow-x-visible overflow-y-clip leading-none tabular-nums'>
      <div className='invisible'>0</div>
      {Array.from({ length: 10 }, (_, i) => (
        <Number key={i} mv={animatedValue} number={i} />
      ))}
    </div>
  );
}

function Number({ mv, number }: { mv: MotionValue<number>; number: number }) {
  const uniqueId = useId();
  const [ref, bounds] = useMeasure();

  const y = useTransform(mv, (latest) => {
    if (!bounds.height) return 0;
    const placeValue = latest % 10;
    const offset = (10 + number - placeValue) % 10;
    let memo = offset * bounds.height;

    if (offset > 5) {
      memo -= 10 * bounds.height;
    }

    return memo;
  });

  // don't render the animated number until we know the height
  if (!bounds.height) {
    return (
      <span ref={ref} className='invisible absolute'>
        {number}
      </span>
    );
  }

  return (
    <motion.span
      style={{ y }}
      layoutId={`${uniqueId}-${number}`}
      className='absolute inset-0 flex items-center justify-center'
      transition={TRANSITION}
      ref={ref}
    >
      {number}
    </motion.span>
  );
}

type SlidingNumberProps = {
  value: number;
  decimals?: number;
  padStart?: boolean;
  decimalSeparator?: string;
};

export function SlidingNumber({
  value,
  decimals,
  padStart = false,
  decimalSeparator = '.',
}: SlidingNumberProps) {
  const safeValue = globalThis.Number.isFinite(value) ? value : 0;
  const absValue = Math.abs(safeValue);
  const formattedAbs =
    typeof decimals === 'number' && decimals >= 0
      ? absValue.toFixed(decimals)
      : absValue.toString();
  const formatted = `${safeValue < 0 ? '-' : ''}${formattedAbs.replace('.', decimalSeparator)}`;
  const [integerPart, decimalPart] = formattedAbs.split('.');
  const integerValue = parseInt(integerPart, 10) || 0;
  const paddedInteger =
    padStart && integerValue < 10 ? `0${integerPart}` : integerPart;
  const integerDigits = paddedInteger.split('');
  const integerPlaces = integerDigits.map((_, i) =>
    Math.pow(10, integerDigits.length - i - 1)
  );
  const decimalValue = decimalPart ? parseInt(decimalPart, 10) || 0 : 0;

  return (
    <span className='inline-flex items-center tabular-nums'>
      <span className='sr-only'>{formatted}</span>
      <span aria-hidden='true' className='inline-flex items-center'>
        {safeValue < 0 && '-'}
        {integerDigits.map((_, index) => (
          <Digit
            key={`pos-${integerPlaces[index]}`}
            value={integerValue}
            place={integerPlaces[index]}
          />
        ))}
        {decimalPart !== undefined && decimalPart.length > 0 && (
          <>
            <span>{decimalSeparator}</span>
            {decimalPart.split('').map((_, index) => (
              <Digit
                key={`decimal-${index}`}
                value={decimalValue}
                place={Math.pow(10, decimalPart.length - index - 1)}
              />
            ))}
          </>
        )}
      </span>
    </span>
  );
}
