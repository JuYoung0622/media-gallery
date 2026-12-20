# 영상 갤러리

`data.json`을 읽어 정적 갤러리를 만들고 GitHub Pages에 배포합니다.

- 카테고리별 탭, 포스터 썸네일, 클릭하면 영상 재생
- 항목마다 다운로드 버튼과 출처 링크
- 빌드할 때 각 항목의 `video_url`을 `public/media/{id}.mp4`로 `curl` 다운로드해서 사이트에서 직접 호스팅
- 카드 내용은 정적 HTML로 들어가서, JavaScript를 실행하지 않는 AI도 읽을 수 있음. `data.json`도 같은 경로에 같이 올라감

## 접근 제한: 비밀 주소

사이트는 `https://<계정>.github.io/<저장소>/<GALLERY_PATH>/` 아래에만 있습니다.
사이트 루트는 빈 페이지이고, `robots.txt`와 `noindex`로 검색 노출을 막습니다.
주소를 아는 사람과 AI는 누구나 볼 수 있으므로 링크를 아무 데나 올리지 마세요.

## 설정 (저장소 Settings)

| 위치 | 이름 | 값 |
|---|---|---|
| Secrets and variables → Actions → Secrets | `GALLERY_PATH` | 16자 이상의 영문·숫자·`-`·`_` |
| Secrets and variables → Actions → Secrets | `GALLERY_DATA` | `data.json` 내용 전체 (48KB 이하). 저장소가 공개라서 여기 둡니다 |
| Secrets and variables → Actions → Variables (선택) | `GALLERY_TITLE` | 페이지 제목 |
| Pages → Build and deployment → Source | | **GitHub Actions** |

`GALLERY_DATA`가 비어 있으면 저장소의 `data.json`을 씁니다. 공개 저장소에 올리면 내용이 공개되니 주의하세요(`.gitignore`에 들어 있음).

`main`에 push하거나 Actions 탭에서 **Run workflow**를 누르면 빌드·배포됩니다.

## data.json 형식

```json
{
  "items": [
    {
      "id": "a1",
      "title": "제목",
      "category": "카테고리",
      "poster": "https://.../poster.jpg",
      "video_url": "https://.../video.mp4",
      "source": "https://.../원본-페이지"
    }
  ]
}
```

필드 이름은 어느 정도 바꿔 써도 됩니다(`thumbnail`, `source_url` 등, `build.py`의 `FIELD_ALIASES` 참고).
다운로드에 실패한 영상은 원래 주소를 그대로 씁니다. `STRICT=1`이면 실패 시 빌드를 멈춥니다.

## 로컬 빌드

```bash
python3 build.py data.json   # public/ 생성
```

GitHub Pages 사이트는 1GB까지만 올라가므로 영상 총용량이 그보다 크면 다른 호스팅이 필요합니다.
