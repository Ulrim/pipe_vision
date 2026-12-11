/**
 * 검사 이미지 표시 (M10). 인증 fetch→Blob→objectURL 방식으로
 * GET /inspection/{id}/images/{kind} 바이트를 받아 표시한다.
 * - 로딩 중: 스피너 placeholder.
 * - 401/404/네트워크 오류·경로없음: "이미지 없음" placeholder(화면 안 깨짐).
 * 현장 대형 디스플레이 가독성을 위해 큰 폰트 유지.
 */
import { useAuthedImage, type ImageKind } from "@/hooks/useAuthedImage";

export interface ImageViewProps {
  label: string;
  /** 검사 결과 id(없으면 placeholder). */
  inspectionId?: number | null;
  /** raw(원본) | result(판정 오버레이). 기본 result. */
  kind?: ImageKind;
  /**
   * 고정화면(파이 7") 모드: 고정 종횡비(aspect-video) 대신 **남는 높이를
   * 그대로 채운다**. 480px 화면에서는 종횡비를 강제하면 이미지가 넘쳐
   * 스크롤이 생기거나 반대로 빈 공간이 남는다. 캡션도 생략(자리 절약 —
   * 무슨 이미지인지는 화면 맥락으로 자명하다).
   */
  fill?: boolean;
}

export function ImageView({
  label,
  inspectionId,
  kind = "result",
  fill = false,
}: ImageViewProps) {
  const { url, status } = useAuthedImage(inspectionId, kind);

  return (
    <figure
      className={
        fill
          ? "flex min-h-0 flex-1 flex-col"
          : "flex flex-col items-center"
      }
      data-testid="image-view"
    >
      {/* 사진이 뜨면 여백을 어둡게 — 결과 사진은 바탕이 검어서, 흰 여백 한가운데 검은 띠가
          떠 있으면 사진이 깨진 것처럼 보였다(15.6" FHD 실측). */}
      <div
        className={`flex items-center justify-center overflow-hidden ${
          fill
            ? `min-h-0 w-full flex-1 ${status === "ready" ? "bg-gray-900" : "bg-gray-100"}`
            : "aspect-video w-full rounded-lg border-2 border-dashed border-gray-300 bg-gray-50"
        }`}
        data-status={status}
      >
        {status === "ready" && url ? (
          <img
            src={url}
            alt={label}
            className="h-full w-full object-contain"
            data-testid="image-view-img"
          />
        ) : status === "loading" ? (
          <span
            className="text-hmi-body font-bold text-gray-500 motion-safe:animate-pulse"
            data-testid="image-view-loading"
          >
            사진 불러오는 중…
          </span>
        ) : (
          <span className="text-hmi-body font-bold text-gray-500" data-testid="image-view-empty">
            사진 없음
          </span>
        )}
      </div>
      {!fill && (
        <figcaption className="mt-1 text-sm font-medium text-gray-500">
          {label}
        </figcaption>
      )}
    </figure>
  );
}
