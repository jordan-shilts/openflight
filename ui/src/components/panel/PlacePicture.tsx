import type { RigSetupId } from '../../stores/useRigSetupStore';

/** A ball in front of a screen, or in front of a flag. */
export function PlacePicture({ place }: { place: RigSetupId }) {
  return (
    <svg className="setup-drawing" viewBox="0 0 200 130" aria-hidden="true">
      {place === 'simulator' ? (
        <>
          <path className="place-picture__room" d="M22 14H178V96H22Z" />
          <path className="setup-drawing__ground" d="M-300 96H500V600H-300Z" />
          <path className="setup-drawing__line" d="M100 104Q104 52 128 44" />
        </>
      ) : (
        <>
          <path className="setup-drawing__ground" d="M-300 74H0Q60 52 112 66T200 62H500V600H-300Z" />
          <path className="room-picture__pole" d="M146 18V68" />
          <path className="setup-drawing__flag" d="M146 18l32 11l-32 11z" />
          <path className="setup-drawing__line setup-drawing__line--grass" d="M70 98Q92 26 138 62" />
        </>
      )}
      <circle className="setup-drawing__ball" cx={place === 'simulator' ? 100 : 66} cy="108" r="8" />
    </svg>
  );
}
