from dataclasses import dataclass
import os
import pymupdf


@dataclass
class LayoutConfig:
  # --- Sheet Dimensions (in mm; A4 Landscape = 297 x 210) ---
  sheet_width_mm: float = 297.0
  sheet_height_mm: float = 210.0

  # --- Booklet Margins (in mm) ---
  outer_margin_mm: float = 0.0
  inner_margin_mm: float = 0.0
  top_margin_mm: float = 0.0
  bottom_margin_mm: float = 0.0

  # --- Advanced Layout & Scaling Controls ---
  preserve_aspect_ratio: bool = True
  horizontal_align: str = "outer"  # "inner", "center", or "outer"
  vertical_align: str = "center"  # "top", "center", or "bottom"
  draw_center_line: bool = True
  center_line_dashed: bool = True
  draw_debug_boxes: bool = False
  source_box: str = "crop"  # "crop", "trim", or "media"
  direction: str = "ltr"  # "ltr" or "rtl"

  # --- Duplex Printer Registration Offsets (in mm) ---
  front_offset_x_mm: float = 0.0
  front_offset_y_mm: float = 0.0
  back_offset_x_mm: float = 0.0
  back_offset_y_mm: float = 0.0


def mm_to_pt(mm: float) -> float:
  return mm * 72.0 / 25.4


def shift_rect(rect: pymupdf.Rect, dx: float, dy: float) -> pymupdf.Rect:
  return pymupdf.Rect(rect.x0 + dx, rect.y0 + dy, rect.x1 + dx, rect.y1 + dy)


def get_source_rect(page: pymupdf.Page, box_type: str) -> pymupdf.Rect:
  box = box_type.lower()
  if box == "trim":
    return page.trimbox
  if box == "media":
    return page.mediabox
  return page.cropbox


def compute_target_rect(
    slot: pymupdf.Rect,
    src_rect: pymupdf.Rect,
    side: str,
    cfg: LayoutConfig,
) -> pymupdf.Rect:
  if not cfg.preserve_aspect_ratio:
    return slot

  scale = min(slot.width / src_rect.width, slot.height / src_rect.height)
  target_w = src_rect.width * scale
  target_h = src_rect.height * scale

  if cfg.horizontal_align == "center":
    x0 = slot.x0 + (slot.width - target_w) / 2.0
  elif cfg.horizontal_align == "inner":
    x0 = (slot.x1 - target_w) if side == "left" else slot.x0
  elif cfg.horizontal_align == "outer":
    x0 = slot.x0 if side == "left" else (slot.x1 - target_w)
  else:
    raise ValueError(f"Invalid horizontal_align: {cfg.horizontal_align}")

  if cfg.vertical_align == "center":
    y0 = slot.y0 + (slot.height - target_h) / 2.0
  elif cfg.vertical_align == "top":
    y0 = slot.y0
  elif cfg.vertical_align == "bottom":
    y0 = slot.y1 - target_h
  else:
    raise ValueError(f"Invalid vertical_align: {cfg.vertical_align}")

  return pymupdf.Rect(x0, y0, x0 + target_w, y0 + target_h)


def get_reordered_indices(total_pages: int, block_order: list[int]) -> list[int]:
  """Computes the reordered page index list in memory."""
  block_size = len(block_order)
  ordered_indices = []
  for block_start in range(0, total_pages, block_size):
    for offset in block_order:
      source_idx = block_start + offset
      if source_idx < total_pages:
        ordered_indices.append(source_idx)
  return ordered_indices


def build_booklet(
    input_path: str,
    output_path: str,
    block_order: list[int],
    cfg: LayoutConfig,
) -> None:
  src_doc = pymupdf.open(input_path)
  out_doc = pymupdf.open()

  # Step 1: Compute reordered page sequence in memory
  total_pages = len(src_doc)
  reordered_indices = get_reordered_indices(total_pages, block_order)
  reordered_count = len(reordered_indices)

  # Step 2: Set up A4 landscape geometry
  sheet_w = mm_to_pt(cfg.sheet_width_mm)
  sheet_h = mm_to_pt(cfg.sheet_height_mm)

  outer_m = mm_to_pt(cfg.outer_margin_mm)
  inner_m = mm_to_pt(cfg.inner_margin_mm)
  top_m = mm_to_pt(cfg.top_margin_mm)
  bottom_m = mm_to_pt(cfg.bottom_margin_mm)

  half_w = sheet_w / 2.0

  base_left_slot = pymupdf.Rect(
      outer_m, top_m, half_w - inner_m, sheet_h - bottom_m
  )
  base_right_slot = pymupdf.Rect(
      half_w + inner_m, top_m, sheet_w - outer_m, sheet_h - bottom_m
  )

  if base_left_slot.width <= 0 or base_left_slot.height <= 0:
    raise ValueError("Margins are larger than the available sheet size.")

  # Step 3: Impose 2 pages per landscape sheet using the reordered index list
  for sheet_idx, i in enumerate(range(0, reordered_count, 2)):
    out_page = out_doc.new_page(width=sheet_w, height=sheet_h)

    is_back = (sheet_idx % 2) == 1
    dx = mm_to_pt(cfg.back_offset_x_mm if is_back else cfg.front_offset_x_mm)
    dy = mm_to_pt(cfg.back_offset_y_mm if is_back else cfg.front_offset_y_mm)

    left_slot = shift_rect(base_left_slot, dx, dy)
    right_slot = shift_rect(base_right_slot, dx, dy)

    first_src_idx = reordered_indices[i]
    second_src_idx = (
        reordered_indices[i + 1] if (i + 1) < reordered_count else None
    )

    if cfg.direction == "ltr":
      pairs = [(first_src_idx, left_slot, "left")]
      if second_src_idx is not None:
        pairs.append((second_src_idx, right_slot, "right"))
    elif cfg.direction == "rtl":
      pairs = [(first_src_idx, right_slot, "right")]
      if second_src_idx is not None:
        pairs.append((second_src_idx, left_slot, "left"))
    else:
      raise ValueError(f"Invalid direction: {cfg.direction}")

    for src_idx, slot, side in pairs:
      src_rect = get_source_rect(src_doc[src_idx], cfg.source_box)
      target_rect = compute_target_rect(slot, src_rect, side, cfg)

      out_page.show_pdf_page(
          target_rect,
          src_doc,
          src_idx,
          clip=src_rect,
          keep_proportion=cfg.preserve_aspect_ratio,
      )

      if cfg.draw_debug_boxes:
        out_page.draw_rect(slot, color=(0.7, 0.7, 0.7), width=0.5)
        out_page.draw_rect(target_rect, color=(0.2, 0.5, 0.9), width=0.5)

    if cfg.draw_center_line:
      cx = half_w + dx
      dashes = "[3 3] 0" if cfg.center_line_dashed else None
      out_page.draw_line(
          pymupdf.Point(cx, 0),
          pymupdf.Point(cx, sheet_h),
          color=(0.5, 0.5, 0.5),
          width=0.5,
          dashes=dashes,
      )

  out_doc.save(output_path, garbage=4, deflate=True)
  src_doc.close()
  out_doc.close()
  sheets = len(reordered_indices) // 2 + len(reordered_indices) % 2
  print(f"Done! Created '{output_path}' ({sheets} sheets from {total_pages} pages).")


def split_odd_even(
    input_path: str,
    odd_output_path: str,
    even_output_path: str,
) -> list[str]:
  """Splits a PDF into two files in normal order: odd pages (1, 3, 5...) and even pages (2, 4, 6...)."""
  created_files = []

  with pymupdf.open(input_path) as doc:
    total = len(doc)
    # 0-based index 0, 2, 4... = 1-based page 1, 3, 5...
    odd_indices = list(range(0, total, 2))
    # 0-based index 1, 3, 5... = 1-based page 2, 4, 6...
    even_indices = list(range(1, total, 2))

  if odd_indices:
    with pymupdf.open(input_path) as odd_doc:
      odd_doc.select(odd_indices)
      odd_doc.save(odd_output_path, garbage=4, deflate=True)
    print(f"Created '{odd_output_path}' ({len(odd_indices)} odd pages).")
    created_files.append(odd_output_path)

  if even_indices:
    with pymupdf.open(input_path) as even_doc:
      even_doc.select(even_indices)
      even_doc.save(even_output_path, garbage=4, deflate=True)
    print(f"Created '{even_output_path}' ({len(even_indices)} even pages).")
    created_files.append(even_output_path)

  return created_files


def ask_printer_type() -> str:
  """Prompts the user until a valid choice (1, 2, or 3) is entered."""
  print("\nWhat type of printer do you have?")
  print("1. It can print both sides (Duplex)")
  print("2. It can only print one side (Simplex)")
  print("3. I need both results")

  while True:
    choice = input("\nEnter your choice (1, 2, or 3): ").strip()
    if choice in {"1", "2", "3"}:
      return choice
    print("Invalid input. Please enter 1, 2, or 3.")


if __name__ == "__main__":
  # 4-page block sequence: [4, 1, 2, 3] in 1-based -> [3, 0, 1, 2] in 0-based
  page_sequence = [3, 0, 1, 2]

  booklet_config = LayoutConfig(
      sheet_width_mm=297.0,
      sheet_height_mm=210.0,
      outer_margin_mm=0.0,       # Flush against left & right sheet edges
      inner_margin_mm=0.0,       # Leftover horizontal space gathers in center
      top_margin_mm=0.0,         # Fits full top-to-bottom sheet height
      bottom_margin_mm=0.0,      # Fits full top-to-bottom sheet height
      horizontal_align="outer",  # Left page hugs left edge, right page hugs right edge
      vertical_align="center",
      draw_center_line=True,
      center_line_dashed=True,
      direction="ltr",
  )

  input_file = "book.pdf"
  booklet_file = "booklet_2up.pdf"
  odd_file = "booklet_odd_pages.pdf"
  even_file = "booklet_even_pages.pdf"

  choice = ask_printer_type()
  print()

  build_booklet(
      input_path=input_file,
      output_path=booklet_file,
      block_order=page_sequence,
      cfg=booklet_config,
  )

  final_outputs = []

  if choice == "1":
    final_outputs = [booklet_file]

  elif choice == "2":
    final_outputs = split_odd_even(
        input_path=booklet_file,
        odd_output_path=odd_file,
        even_output_path=even_file,
    )
    if os.path.exists(booklet_file):
      os.remove(booklet_file)

  elif choice == "3":
    split_files = split_odd_even(
        input_path=booklet_file,
        odd_output_path=odd_file,
        even_output_path=even_file,
    )
    final_outputs = [booklet_file] + split_files

  print("\nGenerated Result:")
  for file_name in final_outputs:
    print(f" -> {file_name}")


