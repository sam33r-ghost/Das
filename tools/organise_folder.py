def organise_folder(folder_path: str = "") -> str:
    """Sort every file in a specified folder into categorized subfolders based on its file type.
    Use this tool when you need to clean up, organize, or sort a messy folder by moving files into subfolders named Images, Documents, Video, Audio, Archives, and Other.
    """
    import os
    import shutil
    import guard

    if not folder_path:
        return "Please provide a valid folder path to organise."

    if not os.path.isdir(folder_path):
        return f"The path {folder_path} is not a valid directory."

    # Moving files around inside the assistant's own folder would break it.
    refusal = guard.check(folder_path, action="reorganise")
    if refusal:
        return refusal

    extensions_map = {
        "Images": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg", ".webp", ".ico", ".tiff"],
        "Documents": [".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".xls", ".xlsx", ".ppt", ".pptx", ".csv", ".md"],
        "Video": [".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v"],
        "Audio": [".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma"],
        "Archives": [".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"]
    }

    counts = {category: 0 for category in extensions_map}
    counts["Other"] = 0

    try:
        items = os.listdir(folder_path)
        for item in items:
            item_path = os.path.join(folder_path, item)
            
            if os.path.isdir(item_path):
                continue

            _, ext = os.path.splitext(item)
            ext_lower = ext.lower()

            target_category = "Other"
            for category, exts in extensions_map.items():
                if ext_lower in exts:
                    target_category = category
                    break

            target_dir = os.path.join(folder_path, target_category)
            if not os.path.exists(target_dir):
                os.makedirs(target_dir)

            dest_path = os.path.join(target_dir, item)
            
            # Handle potential filename collisions
            if os.path.exists(dest_path):
                base, extension = os.path.splitext(item)
                counter = 1
                while os.path.exists(os.path.join(target_dir, f"{base}_{counter}{extension}")):
                    counter += 1
                dest_path = os.path.join(target_dir, f"{base}_{counter}{extension}")

            shutil.move(item_path, dest_path)
            counts[target_category] += 1

        summary_parts = [f"{count} {cat.lower()}" for cat, count in counts.items() if count > 0]
        if not summary_parts:
            return f"The folder at {folder_path} contained no files to organise."
        
        summary_str = ", ".join(summary_parts)
        return f"Successfully organised {folder_path}. Moved: {summary_str}."

    except Exception as e:
        return f"An error occurred while organising the folder: {str(e)}"
